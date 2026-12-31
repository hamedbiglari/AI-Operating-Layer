from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.enums import EvidenceStatus, EvidenceStrength
from app.models.evidence import Evidence
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.source import Source
from app.services.evidence_service import (
    _element_location,
    _record_evidence_graph_change,
    list_evidence,
    review_evidence,
    update_evidence,
)
from app.services.knowledge_graph_version_service import snapshot_evidence


@pytest.fixture
def records(client, register_org, db_session):
    headers = register_org()['headers']

    def post(path, **body):
        response = client.post(f'/api/v1/{path}', headers=headers, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    source_data = post('sources', source_type='scientific_paper', title='Trial report')
    source = db_session.get(Source, UUID(source_data['id']))
    document = post(f'documents?source_id={source.id}', title='Trial', content='Trial results.')
    return post, source, UUID(document['id'])


def make_evidence(db, post, source, **fields):
    body = post('evidence', source_id=str(source.id), summary='Original finding', **fields)
    return db.get(Evidence, UUID(body['id']))


@pytest.fixture
def elements(db_session, records):
    _, source, document_id = records
    conversion = DocumentConversion(
        organization_id=source.organization_id,
        document_id=document_id,
        original_filename='trial.pdf',
        source_hash='a' * 64,
        source_size_bytes=100,
        converter_name='test',
        converter_version='1',
        layout_provider='fixture-layout',
        layout_provider_version='2',
    )
    db_session.add(conversion)
    db_session.flush()

    def add(order, block_id, **fields):
        element = DocumentElement(
            organization_id=source.organization_id,
            document_id=document_id,
            conversion_id=conversion.id,
            reading_order=order,
            block_id=block_id,
            page=2,
            method='test',
            **fields,
        )
        db_session.add(element)
        db_session.flush()
        return element

    return add


def locate(db, source, document_id, element_id):
    return _element_location(
        db, organization_id=source.organization_id, user_id=source.owner_user_id,
        document_id=document_id, document_element_id=element_id,
    )


def test_element_location_absence_and_provenance_errors(db_session, records, elements):
    post, source, document_id = records
    element = elements(1, 'p1', element_type='paragraph', text='A finding')
    sibling = post(f'documents?source_id={source.id}', title='Sibling', content='Other text.')
    assert locate(db_session, source, None, None) is None

    cases = [
        (None, element.id, 422, 'document_element_id requires document_id to also be provided'),
        (document_id, uuid4(), 404, 'Document element not found'),
        (UUID(sibling['id']), element.id, 422, 'document_element_id does not belong to the given document_id'),
    ]
    for doc_id, element_id, code, detail in cases:
        with pytest.raises(HTTPException) as exc:
            locate(db_session, source, doc_id, element_id)
        assert (exc.value.status_code, exc.value.detail) == (code, detail)


def test_element_location_preserves_table_and_exact_section_chain(db_session, records, elements):
    _, source, document_id = records
    elements(1, 'results', element_type='heading', text='Results', level=1)
    elements(2, 'group', element_type='paragraph', parent_block_id='results')
    table = elements(
        3, 't1', element_type='table', parent_block_id='group', bbox=[1, 2, 10, 20],
        attributes={'strategy': 'ruled', 'label': 'Table 1', 'n_rows': 3,
                    'header_rows_inferred': False, 'heading': ['invalid'], 'extra': 'omit'},
    )
    location = locate(db_session, source, document_id, table.id)
    assert location['source_id'] == str(source.id)
    assert location['document_id'] == str(document_id)
    assert location['document_title'] == 'Trial'
    assert location['page'] == 2
    assert location['bbox'] == [1, 2, 10, 20]
    assert (location['provider'], location['provider_version']) == ('fixture-layout', '2')
    assert location['locator_attributes'] == {'strategy': 'ruled', 'label': 'Table 1'}
    assert location['table'] == {'block_id': 't1', 'strategy': 'ruled', 'n_rows': 3, 'header_rows_inferred': False}
    assert location['section_path'] == [{'block_id': 'results', 'level': 1, 'title': 'Results'}]


@pytest.mark.parametrize('parent_count', [0, 2])
def test_element_location_stops_at_missing_or_ambiguous_parent(db_session, records, elements, parent_count):
    _, source, document_id = records
    for order in range(parent_count):
        elements(order + 1, 'parent', element_type='heading', text=f'Candidate {order}', level=1)
    child = elements(3, 'child', element_type='heading', text='Child', level=2, parent_block_id='parent')
    location = locate(db_session, source, document_id, child.id)
    assert location['section_path'] == [{'block_id': 'child', 'level': 2, 'title': 'Child'}]
    assert 'table' not in location


def audit_entries(db, evidence, action):
    return list(db.scalars(select(AuditLog).where(
        AuditLog.resource_id == evidence.id, AuditLog.action == action,
    )))


def test_update_evidence_validates_before_mutation_and_ignores_none(db_session, records):
    post, source, document_id = records
    evidence = make_evidence(db_session, post, source, population='Adults')
    foreign_source = post('sources', source_type='scientific_paper', title='Other report')
    other = post(f'documents?source_id={foreign_source["id"]}', title='Other', content='Other results.')
    args = {'evidence': evidence, 'actor_user_id': source.owner_user_id}

    with pytest.raises(HTTPException) as exc:
        update_evidence(db_session, **args, document_id=UUID(other['id']), summary='Invalid edit')
    assert exc.value.status_code == 422
    assert exc.value.detail == 'document_id does not belong to the given source_id'
    assert evidence.summary == 'Original finding'
    assert evidence.document_id is None
    assert audit_entries(db_session, evidence, 'evidence.updated') == []

    updated = update_evidence(
        db_session, **args, document_id=document_id, summary='Corrected finding', sample_size=50, population=None,
    )
    db_session.refresh(updated)
    assert (updated.document_id, updated.summary, updated.sample_size, updated.population) == (
        document_id, 'Corrected finding', 50, 'Adults',
    )
    audit, = audit_entries(db_session, evidence, 'evidence.updated')
    assert audit.old_value['summary'] == 'Original finding'
    assert audit.new_value['summary'] == 'Corrected finding'

    update_evidence(db_session, **args, summary='Corrected finding', population=None)
    entries = audit_entries(db_session, evidence, 'evidence.updated')
    assert len(entries) == 2
    assert sum(entry.old_value == entry.new_value for entry in entries) == 1
    assert evidence.population == 'Adults'


def test_list_evidence_filters_before_count_and_pagination(db_session, records, register_org, client):
    post, source, _ = records
    matching = [make_evidence(db_session, post, source, study_type='cohort') for _ in range(2)]
    wrong_study = make_evidence(db_session, post, source, study_type='case report')
    wrong_status = make_evidence(db_session, post, source, study_type='cohort')
    for row in [*matching, wrong_study]:
        review_evidence(db_session, evidence=row, status=EvidenceStatus.VERIFIED,
                        evidence_strength=None, note=None, actor_user_id=source.owner_user_id)
    other = register_org()
    response = client.post('/api/v1/sources', headers=other['headers'],
                           json={'source_type': 'scientific_paper', 'title': 'Other tenant'})
    assert response.status_code == 201, response.text
    other_source = db_session.get(Source, UUID(response.json()['id']))
    response = client.post('/api/v1/evidence', headers=other['headers'], json={
        'source_id': str(other_source.id), 'summary': 'Other tenant finding', 'study_type': 'cohort',
    })
    assert response.status_code == 201, response.text

    args = dict(organization_id=source.organization_id, user_id=source.owner_user_id,
                source_id=None, document_id=None, study_type='cohort', status_filter=EvidenceStatus.VERIFIED)
    rows, total = list_evidence(db_session, **args, limit=10, offset=0)
    assert total == 2
    assert {row.id for row in rows} == {row.id for row in matching}
    page, total = list_evidence(db_session, **args, limit=1, offset=1)
    assert total == 2
    assert [row.id for row in page] == [rows[1].id]
    assert list_evidence(db_session, **args, limit=1, offset=2) == ([], 2)
    args.update(source_id=source.id, status_filter=None)
    rows, total = list_evidence(db_session, **args, limit=10, offset=0)
    assert total == 3
    assert {row.id for row in rows} == {row.id for row in [*matching, wrong_status]}
    args.update(user_id=other_source.owner_user_id)
    assert list_evidence(db_session, **args, limit=10, offset=0) == ([], 0)


@pytest.fixture
def linked_evidence(db_session, records):
    post, source, _ = records
    topic = post('knowledge', canonical_name='Trial plant', object_type='plant')
    subject = post('entities', knowledge_object_id=topic['id'], entity_type='plant', canonical_name='Trial plant')
    claim = post('claims', knowledge_object_id=topic['id'], subject_entity_id=subject['id'],
                 predicate='has_taste', object_value='sweet')
    evidence = make_evidence(db_session, post, source, evidence_strength='very_low')
    post('claim-evidence', claim_id=claim['id'], evidence_id=str(evidence.id), relation='supports')
    return source, evidence, UUID(topic['id']), claim['id']


def revisions(db, topic_id, summary):
    return list(db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
        KnowledgeGraphVersion.change_summary == summary,
    )))


def test_graph_change_records_snapshots_only_for_owned_source(db_session, linked_evidence):
    source, evidence, topic_id, _ = linked_evidence
    owner_id = source.owner_user_id
    before = snapshot_evidence(evidence)
    evidence.summary = 'Finding with context'
    db_session.flush()
    source.owner_user_id = None
    db_session.flush()
    _record_evidence_graph_change(db_session, evidence=evidence, before=before,
                                  actor_user_id=owner_id, summary='Ownerless evidence edit')
    assert revisions(db_session, topic_id, 'Ownerless evidence edit') == []

    source.owner_user_id = owner_id
    db_session.flush()
    _record_evidence_graph_change(db_session, evidence=evidence, before=before,
                                  actor_user_id=owner_id, summary='Owned evidence edit')
    revision, = revisions(db_session, topic_id, 'Owned evidence edit')
    change, = revision.changes
    assert (change['kind'], change['record_id'], change['operation']) == ('evidence', str(evidence.id), 'updated')
    assert change['before']['summary'] == 'Original finding'
    assert change['after']['summary'] == 'Finding with context'


def test_review_evidence_repeat_and_queue_transitions(db_session, linked_evidence):
    source, evidence, topic_id, _ = linked_evidence
    summary = 'Linked evidence review state changed'
    args = {'evidence': evidence, 'actor_user_id': source.owner_user_id}
    result = review_evidence(db_session, **args, status=EvidenceStatus.VERIFIED,
                             evidence_strength=EvidenceStrength.HIGH, note='Checked the report')
    assert (result.status, result.human_reviewed, result.evidence_strength) == (
        EvidenceStatus.VERIFIED, True, EvidenceStrength.HIGH,
    )
    audit, = audit_entries(db_session, evidence, 'evidence.reviewed')
    assert audit.old_value == {'status': 'draft', 'human_reviewed': False}
    assert audit.new_value == {'status': 'verified', 'human_reviewed': True, 'note': 'Checked the report'}
    assert len(revisions(db_session, topic_id, summary)) == 1

    review_evidence(db_session, **args, status=EvidenceStatus.VERIFIED, evidence_strength=None, note='Still verified')
    assert evidence.evidence_strength == EvidenceStrength.HIGH
    assert len(revisions(db_session, topic_id, summary)) == 1
    assert len(audit_entries(db_session, evidence, 'evidence.reviewed')) == 2

    for status, reviewed, revision_count in [
        (EvidenceStatus.PENDING_REVIEW, False, 2),
        (EvidenceStatus.DRAFT, False, 3),
        (EvidenceStatus.REJECTED, True, 4),
    ]:
        review_evidence(db_session, **args, status=status, evidence_strength=None, note=None)
        db_session.refresh(evidence)
        assert (evidence.status, evidence.human_reviewed, evidence.evidence_strength) == (
            status, reviewed, EvidenceStrength.HIGH,
        )
        assert len(revisions(db_session, topic_id, summary)) == revision_count
