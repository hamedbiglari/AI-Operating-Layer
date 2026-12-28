import json
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.entity import Entity
from app.models.entity_resolution_decision import EntityResolutionDecision
from app.models.entity_resolution_review_event import EntityResolutionReviewEvent
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.schemas.entity_resolution import (
    EntityResolutionDecisionCreate,
    EntityResolutionNewEntityCreate,
)
from app.services.entity_resolution_service import (
    _package_or_404,
    _resolution_candidates,
    apply_confirmed_entity_resolutions,
    create_entity_from_unmatched_candidate,
    review_entity_resolution_suggestion,
)


UNKNOWN = 'Qzorbalia specimen'
SIMILAR = 'Qzorbalia specimens'
INVALID_DECISIONS = 'Every applied decision must be confirmed and belong to this package'


def _claim(local_id='claim-1', subject=UNKNOWN, **fields):
    return {
        'local_id': local_id, 'subject': subject, 'predicate': 'contains',
        'object_value': 'mannitol', **fields,
    }


def _offer(local_id='claim-1', candidate_id=None, subject=UNKNOWN):
    return {'local_id': local_id, 'entity_resolution_suggestions': [
        {'role': 'subject', 'unknown_name': subject,
         'candidates': [{'entity_id': str(candidate_id or uuid4())}]},
    ]}


def _count(db, model, *filters):
    return db.scalar(select(func.count()).select_from(model).where(*filters))


def _child_count(db, package):
    return _count(db, KnowledgeTransferRecord, KnowledgeTransferRecord.reprocessed_from_id == package.id)


def _assert_http_error(call, status, detail):
    with pytest.raises(HTTPException) as raised:
        call()
    assert raised.value.status_code == status
    assert raised.value.detail == detail


@pytest.fixture
def scenario(db_session, client, register_org):
    org = register_org()
    organization_id = UUID(org['organization']['id'])
    actor_id = UUID(org['user']['id'])

    def post(path, body):
        response = client.post(path, headers=org['headers'], json=body)
        assert response.status_code in (200, 201), response.text
        return response.json()

    topic = post('/api/v1/knowledge', {'canonical_name': 'Toranjebin', 'object_type': 'plant'})
    topic_id = UUID(topic['id'])

    def entity(name):
        row = post('/api/v1/entities', {
            'knowledge_object_id': str(topic_id), 'canonical_name': name, 'entity_type': 'plant',
        })
        return db_session.get(Entity, UUID(row['id']))

    def package(claims=None, *, unresolved=(UNKNOWN,), validation=None):
        claims = [_claim()] if claims is None else claims
        if validation is None:
            validation = [{'local_id': claim['local_id'], 'accepted': False} for claim in claims]
        row = KnowledgeTransferRecord(
            organization_id=organization_id, knowledge_object_id=topic_id,
            submitted_by=f'user:{actor_id}', package_hash=uuid4().hex + uuid4().hex,
            raw=json.dumps({'ktp_version': 1, 'claims': claims}), ktp_version=1,
            status='nothing_accepted', validation={'claims': validation},
            reconciliation={'entity_candidates': list(unresolved)},
        )
        db_session.add(row)
        db_session.flush()
        return row

    def decision(row, candidate, *, verdict='confirmed_match', created=False):
        reason = 'human_created_new_entity' if created else 'normalized_name_similarity'
        saved = EntityResolutionDecision(
            organization_id=organization_id, package_id=row.id, knowledge_object_id=topic_id,
            local_id='claim-1', role='subject', unknown_name=UNKNOWN,
            candidate_entity_id=candidate.id, decision=verdict,
            suggestion_snapshot={'match_reason': reason},
            notes='Existing owner review', reviewer_user_id=actor_id,
        )
        db_session.add(saved)
        db_session.flush()
        return saved

    def args(row):
        return {'package_id': row.id, 'organization_id': organization_id, 'actor_user_id': actor_id}

    def evidence():
        quote = 'Toranjebin contains mannitol as its principal sugar alcohol'
        source = post('/api/v1/sources', {'source_type': 'scientific_paper', 'title': 'Fixture paper'})
        document = post(f"/api/v1/documents?source_id={source['id']}", {
            'title': 'Fixture document', 'content': quote,
        })
        return [{'source_id': source['id'], 'document_id': document['id'], 'quote': quote}]

    return db_session, entity, package, decision, args, evidence


@pytest.mark.parametrize('lock', [False, True])
def test_package_lookup_is_scoped(scenario, register_org, lock):
    db, _, package, _, _, _ = scenario
    row = package()
    other_org = UUID(register_org()['organization']['id'])
    assert _package_or_404(db, package_id=row.id, organization_id=row.organization_id, lock=lock).id == row.id
    for package_id, organization_id in [(uuid4(), row.organization_id), (row.id, other_org)]:
        _assert_http_error(
            lambda: _package_or_404(db, package_id=package_id, organization_id=organization_id, lock=lock),
            404, 'Package not found',
        )


def test_resolution_candidates_explain_creation_eligibility(scenario):
    db, entity, package, _, _, _ = scenario
    exact = 'Toranjebin'
    entity(exact)
    entity(SIMILAR)
    claims = [
        _claim('exact', exact), _claim('similar'), _claim('offered', 'Offered name'),
        _claim('duplicate', 'Duplicate name'), _claim('duplicate', 'Duplicate name'),
        _claim('free', 'New mineral'), _claim('ignored', 'Already resolved'),
        _claim('object', exact, object_value=None, object_entity='Uncatalogued salt'),
    ]
    validation = [{'local_id': claim['local_id']} for claim in claims if claim['local_id'] != 'offered']
    validation.append(_offer('offered', subject='Offered name'))
    row = package(claims, unresolved=(exact.upper(), UNKNOWN, 'Offered name', 'Duplicate name',
                                      'New mineral', 'Uncatalogued salt', None, ' '),
                  validation=validation)
    assert _resolution_candidates(db, package=row) == [
        {'local_id': local_id, 'role': role, 'unknown_name': name,
         'can_create': reason is None, 'reason': reason}
        for local_id, role, name, reason in [
            ('exact', 'subject', exact, 'exact_entity_exists'),
            ('similar', 'subject', UNKNOWN, 'similar_entity_exists'),
            ('duplicate', 'subject', 'Duplicate name', 'ambiguous_local_id'),
            ('duplicate', 'subject', 'Duplicate name', 'ambiguous_local_id'),
            ('free', 'subject', 'New mineral', None),
            ('object', 'subject', exact, 'exact_entity_exists'),
            ('object', 'object_entity', 'Uncatalogued salt', None),
        ]
    ]


def _new_payload(role='subject'):
    return EntityResolutionNewEntityCreate(local_id='claim-1', role=role, entity_type='plant',
                                           notes='Owner confirmed a distinct entity')


@pytest.mark.parametrize(('case', 'status', 'detail'), [
    ('missing', 409, 'The KTP local_id is missing or ambiguous'),
    ('duplicate', 409, 'The KTP local_id is missing or ambiguous'),
    ('non_entity', 422, 'The selected KTP claim endpoint is not an Entity name'),
    ('resolved', 409, 'This Entity name is not an unmatched candidate in the saved package'),
    ('offered', 409, 'A similar Entity was suggested for this claim; review the suggested matches instead'),
    ('exact', 409, 'An exact Entity now exists; refresh the package before resolving it'),
    ('similar', 409, 'A similar Entity now exists; refresh the package and review its suggestions'),
    ('reviewed', 409, 'This claim endpoint already has a saved Entity match review'),
    ('inactive', 409, 'The previously created Entity is no longer active'),
    ('no_history', 409, 'The saved Entity review history is incomplete'),
])
def test_create_rejects_stale_or_ineligible_package_state(scenario, case, status, detail):
    db, entity, package, decision, args, _ = scenario
    claims = {'missing': [_claim('other')], 'duplicate': [_claim(), _claim()]}.get(case)
    row = package(claims, unresolved=() if case == 'resolved' else (UNKNOWN,),
                  validation=[_offer()] if case == 'offered' else None)
    if case in ('exact', 'similar'):
        entity(UNKNOWN if case == 'exact' else SIMILAR)
    if case == 'reviewed':
        decision(row, entity('Toranjebin'), verdict='rejected_match')
    if case in ('inactive', 'no_history'):
        old = entity(UNKNOWN)
        decision(row, old, created=True)
        if case == 'inactive':
            old.merged_into_entity_id = entity('Toranjebin').id
            db.flush()

    entity_scope = Entity.organization_id == row.organization_id
    decision_scope = EntityResolutionDecision.package_id == row.id
    event_scope = EntityResolutionReviewEvent.organization_id == row.organization_id
    before_entities = _count(db, Entity, entity_scope)
    before_decisions = _count(db, EntityResolutionDecision, decision_scope)
    before_events = _count(db, EntityResolutionReviewEvent, event_scope)
    payload = _new_payload('object_entity' if case == 'non_entity' else 'subject')
    _assert_http_error(lambda: create_entity_from_unmatched_candidate(db, **args(row), payload=payload), status, detail)
    assert _count(db, Entity, entity_scope) == before_entities
    assert _count(db, EntityResolutionDecision, decision_scope) == before_decisions
    assert _count(db, EntityResolutionReviewEvent, event_scope) == before_events
    assert _child_count(db, row) == 0


def test_create_persists_review_and_reprocesses_once(scenario):
    db, _, package, _, args, evidence = scenario
    row = package([_claim(evidence=evidence())], unresolved=(UNKNOWN.upper(),))
    original_raw = row.raw
    payload = _new_payload()
    created, decision, event, child = create_entity_from_unmatched_candidate(db, **args(row), payload=payload)
    assert (created.canonical_name, created.entity_type) == (UNKNOWN, 'plant')
    assert decision.candidate_entity_id == created.id
    assert decision.suggestion_snapshot['match_reason'] == 'human_created_new_entity'
    assert (event.decision_id, event.from_decision, event.to_decision, event.notes) == (
        decision.id, None, 'confirmed_match', payload.notes,
    )
    assert child.id != row.id
    assert child.reprocessed_from_id == row.id
    assert child.raw == original_raw
    assert child.validation['claims'][0]['accepted'] is True
    replay = create_entity_from_unmatched_candidate(db, **args(row), payload=payload)
    assert tuple(item.id for item in replay) == (created.id, decision.id, event.id, child.id)
    db.refresh(row)
    assert row.raw == original_raw
    assert row.validation['claims'] == [{'local_id': 'claim-1', 'accepted': False}]
    assert _count(db, Entity, Entity.knowledge_object_id == row.knowledge_object_id,
                  Entity.canonical_name == UNKNOWN) == 1
    assert _count(db, EntityResolutionReviewEvent, EntityResolutionReviewEvent.decision_id == decision.id) == 1
    assert _child_count(db, row) == 1


def _review_payload(candidate_id, verdict='confirmed_match'):
    return EntityResolutionDecisionCreate(local_id='claim-1', role='subject', candidate_entity_id=candidate_id,
                                          decision=verdict, notes=f'Owner recorded {verdict}')


def test_review_rejects_candidate_removed_after_suggestion_was_saved(scenario):
    db, entity, package, _, args, _ = scenario
    candidate = entity(SIMILAR)
    candidate_id = candidate.id
    row = package(validation=[_offer(candidate_id=candidate_id)])
    db.delete(candidate)
    db.flush()
    _assert_http_error(
        lambda: review_entity_resolution_suggestion(db, **args(row), payload=_review_payload(candidate_id)),
        409, 'The suggested Entity is no longer available in this topic',
    )
    assert _count(db, EntityResolutionDecision, EntityResolutionDecision.package_id == row.id) == 0
    assert _count(db, EntityResolutionReviewEvent, EntityResolutionReviewEvent.organization_id == row.organization_id) == 0


def test_review_appends_history_without_applying_match(scenario):
    db, entity, package, _, args, _ = scenario
    candidate = entity(SIMILAR)
    row = package(validation=[_offer(candidate_id=candidate.id)])
    first = review_entity_resolution_suggestion(db, **args(row), payload=_review_payload(candidate.id))
    rejection = _review_payload(candidate.id, 'rejected_match')
    second = review_entity_resolution_suggestion(db, **args(row), payload=rejection)
    assert first.id != second.id
    assert first.decision_id == second.decision_id
    assert (first.from_decision, first.to_decision) == (None, 'confirmed_match')
    assert (second.from_decision, second.to_decision) == ('confirmed_match', 'rejected_match')
    current = db.get(EntityResolutionDecision, second.decision_id)
    assert (current.decision, current.notes, current.unknown_name) == ('rejected_match', rejection.notes, UNKNOWN)
    assert _child_count(db, row) == 0


@pytest.mark.parametrize(('case', 'detail'), [
    ('unknown', INVALID_DECISIONS),
    ('rejected', INVALID_DECISIONS),
    ('other_package', INVALID_DECISIONS),
    ('duplicate_id', INVALID_DECISIONS),
    ('different_targets', 'Only one candidate may be confirmed for a claim endpoint'),
    ('cycle', 'Entity merge redirect cycle detected'),
    ('name_conflict', 'The KTP name now resolves to a different active Entity'),
])
def test_apply_rejects_invalid_decisions_without_reprocessing(scenario, case, detail):
    db, entity, package, decision, args, _ = scenario
    row = package()
    target = entity(SIMILAR)
    verdict = 'rejected_match' if case == 'rejected' else 'confirmed_match'
    saved = decision(package() if case == 'other_package' else row, target, verdict=verdict)
    ids = [saved.id]
    if case == 'unknown':
        ids.append(uuid4())
    if case == 'duplicate_id':
        ids.append(saved.id)
    if case == 'different_targets':
        ids.append(decision(row, entity('Toranjebin')).id)
    if case == 'cycle':
        peer = entity('Toranjebin')
        target.merged_into_entity_id = peer.id
        peer.merged_into_entity_id = target.id
        db.flush()
    if case == 'name_conflict':
        entity(UNKNOWN)

    _assert_http_error(lambda: apply_confirmed_entity_resolutions(db, **args(row), decision_ids=ids), 409, detail)
    assert _child_count(db, row) == 0
    db.refresh(saved)
    assert saved.candidate_entity_id == target.id
    assert saved.decision == verdict


def test_apply_rejects_confirmation_after_candidate_deletion(scenario):
    db, entity, package, decision, args, _ = scenario
    row = package()
    target = entity(SIMILAR)
    saved = decision(row, target)
    saved_id = saved.id
    db.delete(target)
    db.flush()

    assert _count(db, EntityResolutionDecision, EntityResolutionDecision.id == saved_id) == 0
    _assert_http_error(
        lambda: apply_confirmed_entity_resolutions(db, **args(row), decision_ids=[saved_id]),
        409, INVALID_DECISIONS,
    )
    assert _child_count(db, row) == 0


def test_database_rejects_deleting_a_referenced_merge_target(scenario):
    db, entity, _, _, _, _ = scenario
    original = entity(SIMILAR)
    target = entity('Toranjebin')
    target_id = target.id
    original.merged_into_entity_id = target_id
    db.flush()

    with pytest.raises(IntegrityError, match='fk_entities_merged_into_same_topic'):
        with db.begin_nested():
            db.delete(target)
            db.flush()

    db.refresh(original)
    assert original.merged_into_entity_id == target_id
    assert db.get(Entity, target_id) is not None


@pytest.mark.parametrize('redirect_count', [0, 2])
def test_apply_follows_redirects_and_replays_same_child(scenario, redirect_count):
    db, entity, package, decision, args, evidence = scenario
    row = package([_claim(evidence=evidence())])
    original = entity('Toranjebin') if redirect_count == 0 else entity(SIMILAR)
    final = original
    if redirect_count:
        intermediate = entity('Intermediate taxon')
        final = entity('Toranjebin')
        original.merged_into_entity_id = intermediate.id
        intermediate.merged_into_entity_id = final.id
        db.flush()
    saved = decision(row, original)
    request = {**args(row), 'decision_ids': [saved.id]}
    child = apply_confirmed_entity_resolutions(db, **request)
    assert child.id != row.id
    assert child.reprocessed_from_id == row.id
    assert child.raw == row.raw
    verdict = child.validation['claims'][0]
    assert verdict['accepted'] is True
    assert verdict['entity_resolution_applied'] == [{
        'role': 'subject', 'unknown_name': UNKNOWN, 'decision_id': str(saved.id),
        'original_entity_id': str(original.id), 'resolved_entity_id': str(final.id),
    }]
    assert apply_confirmed_entity_resolutions(db, **request).id == child.id
    db.refresh(row)
    assert row.validation['claims'][0]['accepted'] is False
    assert _child_count(db, row) == 1
