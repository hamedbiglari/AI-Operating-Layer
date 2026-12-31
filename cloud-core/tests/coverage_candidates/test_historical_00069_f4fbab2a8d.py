"""Database contracts for category schemas, propagation, and section auditing."""

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_schema import Category, KnowledgeSection, SectionDefinition, SectionPropagation
from app.services import knowledge_schema_service as schema


@pytest.fixture
def owner(register_org):
    return register_org()


def _org(owner):
    return UUID(owner['organization']['id'])


def _user(owner):
    return UUID(owner['user']['id'])


def _category(db, owner, name='Field notes', *, starter=None, parent=None):
    return schema.create_category(
        db, organization_id=_org(owner), name=name, description='Local research',
        starter=starter, parent_category_id=parent,
    )


def _post(client, owner, path, **payload):
    response = client.post(f'/api/v1/{path}', headers=owner['headers'], json=payload)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _topic(db, client, owner, category, name):
    data = _post(client, owner, 'knowledge', canonical_name=name, object_type='plant')
    topic = db.get(KnowledgeObject, UUID(data['id']))
    topic.category_id = category.id
    db.commit()
    return topic


def _sections(db, topic):
    return db.scalars(select(KnowledgeSection).where(
        KnowledgeSection.knowledge_object_id == topic.id,
    )).all()


@pytest.fixture
def section_case(db_session, client, owner):
    category = _category(db_session, owner, starter='generic')
    topic = _topic(db_session, client, owner, category, 'Saffron')
    schema.apply_schema(db_session, organization_id=_org(owner), knowledge_object_id=topic.id)
    section = next(row for row in _sections(db_session, topic) if row.section_key == 'composition')
    return topic, section


def test_create_category_normalizes_slug_and_scopes_uniqueness(db_session, owner, register_org):
    parent = _category(db_session, owner, '  Field_Notes  ')
    assert (parent.name, parent.slug, parent.schema_version) == ('Field_Notes', 'field-notes', 1)
    assert parent.parent_category_id is None
    assert db_session.scalars(select(SectionDefinition).where(
        SectionDefinition.category_id == parent.id,
    )).all() == []

    with pytest.raises(HTTPException) as duplicate:
        _category(db_session, owner, 'field-notes')
    assert duplicate.value.status_code == 409
    assert duplicate.value.detail == 'A category with that name already exists.'

    outsider = register_org()
    foreign = _category(db_session, outsider, 'Field Notes')
    assert foreign.slug == parent.slug and foreign.id != parent.id
    for invalid_parent in (uuid4(), foreign.id):
        with pytest.raises(HTTPException) as missing:
            _category(db_session, owner, 'Plant library', parent=invalid_parent)
        assert missing.value.status_code == 404
        assert missing.value.detail == 'Parent category not found.'

    child = _category(db_session, owner, 'Plant library', starter='medicinal_plant', parent=parent.id)
    defs = db_session.scalars(select(SectionDefinition).where(
        SectionDefinition.category_id == child.id,
    ).order_by(SectionDefinition.position)).all()
    assert child.parent_category_id == parent.id
    assert child.description == 'Local research'
    assert len(defs) == 18
    assert (defs[0].key, defs[0].title) == ('identity', 'Identity')
    assert {'clinical_evidence', 'adulteration'} <= {row.key for row in defs}
    assert [row.position for row in defs] == list(range(18))
    assert all(row.required and row.origin == 'category_schema' and row.schema_version == 1 for row in defs)


def test_invalid_starter_leaves_no_category_after_caller_rollback(db_session, owner):
    with pytest.raises(HTTPException) as invalid:
        with db_session.begin_nested():
            _category(db_session, owner, 'Invalid starter', starter='unknown')
    assert invalid.value.status_code == 422
    assert invalid.value.detail.startswith('starter must be one of:')
    assert db_session.scalar(select(Category.id).where(
        Category.organization_id == _org(owner), Category.slug == 'invalid-starter',
    )) is None


@pytest.fixture
def proposal_case(db_session, client, owner):
    category = _category(db_session, owner)
    source = _topic(db_session, client, owner, category, 'Saffron')
    sibling = _topic(db_session, client, owner, category, 'Thyme')
    definition = schema.add_section_definition(
        db_session, organization_id=_org(owner), category_id=category.id,
        key='harvest_season', title='Harvest season', description=None, required=True,
        origin='discovered', discovered_from_topic_id=source.id,
    )
    proposal = db_session.scalars(select(SectionPropagation).where(
        SectionPropagation.section_definition_id == definition.id,
    )).one()
    assert proposal.knowledge_object_id == sibling.id
    return sibling, definition, proposal


def _decide(db, owner, proposal, *, state='evaluated', status='needs_research', note=None):
    return schema.decide_propagation(
        db, organization_id=_org(owner), propagation_id=proposal.id, state=state,
        resulting_status=status, note=note, actor_user_id=_user(owner),
    )


def test_invalid_propagation_decisions_leave_proposal_pending(db_session, owner, register_org, proposal_case):
    sibling, _, proposal = proposal_case
    outsider = register_org()
    errors = [
        (owner, {'state': 'pending'}, 422, 'state must be evaluated or skipped'),
        (outsider, {}, 404, 'Proposal not found.'),
        (owner, {'state': 'skipped', 'note': '  '}, 422, 'Say why this section does not apply here.'),
        (owner, {'status': None}, 422, 'resulting_status must be one of:'),
        (owner, {'status': 'not_applicable', 'note': '\t'}, 422, 'Closing a section needs a written reason.'),
    ]
    for actor, kwargs, code, message in errors:
        with pytest.raises(HTTPException) as rejected:
            _decide(db_session, actor, proposal, **kwargs)
        assert rejected.value.status_code == code
        assert rejected.value.detail.startswith(message)
        db_session.refresh(proposal)
        assert proposal.state == 'pending'
        assert proposal.resulting_status is proposal.note is proposal.decided_at is proposal.decided_by_user_id is None
        assert _sections(db_session, sibling) == []


@pytest.mark.parametrize('state', ['evaluated', 'skipped'])
def test_deciding_propagation_records_actor_and_materializes_only_evaluation(
    db_session, owner, proposal_case, state,
):
    sibling, definition, proposal = proposal_case
    note = 'Review the harvest window' if state == 'evaluated' else 'Already covered by distribution'
    result = _decide(db_session, owner, proposal, state=state, note=f'  {note}  ')
    db_session.refresh(proposal)
    assert result['id'] == str(proposal.id)
    assert result['state'] == proposal.state == state
    assert result['note'] == proposal.note == note
    assert result['decided_at'] == proposal.decided_at and proposal.decided_at is not None
    assert proposal.decided_by_user_id == _user(owner)
    cells = _sections(db_session, sibling)
    if state == 'evaluated':
        assert result['resulting_status'] == proposal.resulting_status == 'needs_research'
        cell, = cells
        assert (cell.section_definition_id, cell.section_key, cell.status, cell.origin) == (
            definition.id, 'harvest_season', 'needs_research', 'discovered',
        )
    else:
        assert result['resulting_status'] is proposal.resulting_status is None
        assert cells == []


def test_set_section_status_validates_before_writing_and_persists_manual_closure(
    db_session, owner, section_case,
):
    _, section = section_case
    kwargs = dict(organization_id=_org(owner), section_id=section.id, user_id=_user(owner))
    for status, rationale, message in [
        ('unknown', None, 'status must be one of:'),
        ('error', 'Manual error', "'error' is set by the system"),
        ('not_applicable', None, 'Closing a section needs a written reason.'),
        ('no_evidence_found', '  ', 'Closing a section needs a written reason.'),
    ]:
        with pytest.raises(HTTPException) as rejected:
            schema.set_section_status(db_session, **kwargs, status=status, rationale=rationale)
        assert rejected.value.status_code == 422
        assert rejected.value.detail.startswith(message)
        db_session.refresh(section)
        assert section.status == 'needs_research'
        assert section.rationale is None and section.last_audited_at is None

    with pytest.raises(HTTPException) as missing:
        schema.set_section_status(
            db_session, **{**kwargs, 'section_id': uuid4()}, status='not_applicable', rationale='Outside scope',
        )
    assert missing.value.status_code == 404
    assert missing.value.detail == 'Section not found.'

    result = schema.set_section_status(
        db_session, **kwargs, status='not_applicable', rationale='  Outside scope  ',
    )
    db_session.refresh(section)
    assert result['status'] == section.status == section.last_good_status == 'not_applicable'
    assert result['rationale'] == section.rationale == 'Outside scope'
    assert result['last_audited_at'] == section.last_audited_at and section.last_audited_at is not None
    schema.recalculate_section(db_session, organization_id=_org(owner), user_id=_user(owner), section=section)
    db_session.refresh(section)
    assert (section.status, section.rationale) == ('not_applicable', 'Outside scope')


def _stored_status(db, section):
    with db.no_autoflush:
        return db.scalar(select(KnowledgeSection.status).where(KnowledgeSection.id == section.id))


@pytest.mark.parametrize('commit_failure', [False, True])
def test_recalculation_preserves_snapshot_across_query_failures_then_recovers(
    db_session, owner, section_case, commit_failure,
):
    _, section = section_case
    section.status = 'processing'
    section.last_good_status = 'documented'
    section.claim_count = 4
    section.evidence_count = 3
    section.direct_evidence_count = 2
    section.conflict_count = 1
    section.gap_count = 5
    db_session.commit()
    kwargs = dict(organization_id=_org(owner), user_id=_user(owner), section=section)
    connection = db_session.connection()

    class UnavailableClaimRead(RuntimeError):
        pass

    def fail_claim_read(conn, cursor, statement, parameters, context, executemany):
        if 'from claims ' in ' '.join(statement.lower().split()):
            raise UnavailableClaimRead('test connection boundary')

    event.listen(connection, 'before_cursor_execute', fail_claim_read)
    try:
        for persisted_before in ('processing', 'error'):
            assert schema.recalculate_section(db_session, **kwargs, commit=commit_failure) is section
            assert section.status == 'error' and section.last_good_status == 'processing'
            assert section.rationale == 'recalculation failed: UnavailableClaimRead'
            assert section.last_audited_at is not None
            assert (section.claim_count, section.evidence_count, section.direct_evidence_count,
                    section.conflict_count, section.gap_count) == (4, 3, 2, 1, 5)
            assert _stored_status(db_session, section) == ('error' if commit_failure else persisted_before)
            if not commit_failure:
                db_session.flush()
    finally:
        event.remove(connection, 'before_cursor_execute', fail_claim_read)

    assert schema.recalculate_section(db_session, **kwargs) is section
    assert _stored_status(db_session, section) == 'needs_research'
    db_session.refresh(section)
    assert section.last_good_status == 'needs_research'
    assert (section.claim_count, section.evidence_count, section.direct_evidence_count,
            section.conflict_count, section.gap_count) == (0, 0, 0, 0, 0)


def test_counts_unique_linked_evidence_and_only_verified_direct_evidence_as_direct(
    db_session, client, owner, section_case,
):
    topic, section = section_case
    entity = _post(client, owner, 'entities', knowledge_object_id=str(topic.id),
                   entity_type='ingredient', canonical_name='Saffron')
    claims = [
        _post(client, owner, 'claims', knowledge_object_id=str(topic.id), subject_entity_id=entity['id'],
              predicate='contains', object_value=value, claim_type='composition', section_key=key)
        for value, key in [('crocin', 'composition'), ('picrocrocin', 'composition'), ('safranal', 'safety')]
    ]
    kwargs = dict(organization_id=_org(owner), topic_id=topic.id, section_key='composition', user_id=_user(owner))
    baseline = dict(claims=2, approved=0, reviewed=0, evidence=0, direct=0, conflicts=0, gaps=0, shared_gaps=0)
    assert schema._section_counts(db_session, **kwargs) == baseline
    recalc = dict(organization_id=_org(owner), section=section, user_id=_user(owner))
    schema.recalculate_section(db_session, **recalc, commit=False)
    assert (section.status, section.claim_count, section.evidence_count) == ('partial', 2, 0)
    assert _stored_status(db_session, section) == 'needs_research'
    db_session.commit()
    assert _stored_status(db_session, section) == 'partial'

    source = _post(client, owner, 'sources', source_type='scientific_paper', title='Local composition report')
    for directness, verified, claim_indexes in [
        ('direct', True, (0, 1)), ('indirect', True, (0,)),
        ('direct', False, (1,)), ('direct', True, (2,)),
    ]:
        evidence = _post(client, owner, 'evidence', source_id=source['id'], directness=directness,
                         summary=f'Finding for claims {claim_indexes}')
        if verified:
            _post(client, owner, f"evidence/{evidence['id']}/review", status='verified')
        for index in claim_indexes:
            _post(client, owner, 'claim-evidence', claim_id=claims[index]['id'],
                  evidence_id=evidence['id'], relation='supports')

    assert schema._section_counts(db_session, **kwargs) == {**baseline, 'evidence': 3, 'direct': 1}
    schema.recalculate_section(db_session, **recalc)
    db_session.refresh(section)
    assert (section.claim_count, section.evidence_count, section.direct_evidence_count) == (2, 3, 1)


def test_matrix_keeps_topic_only_section_visible_alongside_schema_rows(db_session, client, owner, register_org):
    category = _category(db_session, owner, starter='generic')
    thyme = _topic(db_session, client, owner, category, 'Thyme')
    saffron = _topic(db_session, client, owner, category, 'Saffron')
    schema.apply_schema(db_session, organization_id=_org(owner), knowledge_object_id=saffron.id)
    extra = KnowledgeSection(
        organization_id=_org(owner), knowledge_object_id=thyme.id, section_key='harvest_notes',
        title='Harvest notes', origin='user_added', status='partial', claim_count=2,
    )
    db_session.add(extra)
    db_session.commit()

    result = schema.matrix(db_session, organization_id=_org(owner), category_id=category.id, user_id=_user(owner))
    assert result['category']['id'] == str(category.id)
    assert [topic['name'] for topic in result['topics']] == ['Saffron', 'Thyme']
    assert result['sections'] == 8 and len(result['rows']) == 9
    assert result['sections_outside_schema'] == ['harvest_notes']
    assert result['pending_cross_topic_evaluations'] == 0
    identity = result['rows'][0]
    assert identity['section_key'] == 'identity'
    assert [(cell['exists'], cell['status']) for cell in identity['cells']] == [(True, 'needs_research'), (False, None)]
    row = result['rows'][-1]
    assert (row['section_key'], row['title'], row['origin']) == ('harvest_notes', 'Harvest notes', 'user_added')
    assert row['required'] is False and row['in_schema'] is False
    assert [cell['knowledge_object_id'] for cell in row['cells']] == [str(saffron.id), str(thyme.id)]
    missing, present = row['cells']
    assert missing['exists'] is False and missing['status'] is None
    assert present['exists'] is True and present['section_id'] == str(extra.id)
    assert present['status'] == 'partial' and present['claims'] == 2

    outsider = register_org()
    with pytest.raises(HTTPException) as hidden:
        schema.matrix(db_session, organization_id=_org(outsider), category_id=category.id, user_id=_user(outsider))
    assert hidden.value.status_code == 404
