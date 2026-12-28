from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.claim import Claim
from app.models.entity import Entity
from app.models.entity_merge_event import EntityMergeEvent
from app.models.enums import GraphNodeType, RelationshipValidationStatus
from app.models.knowledge_object import KnowledgeObject
from app.models.relationship import Relationship
from app.models.relationship_review_event import RelationshipReviewEvent
from app.schemas.entity_merge import EntityMergeCreate
from app.services.entity_merge_service import _load_pair, merge_entities, preview_entity_merge


@pytest.fixture
def make_knowledge(client):
    def create(org, name):
        response = client.post(
            '/api/v1/knowledge',
            headers=org['headers'],
            json={'canonical_name': name, 'object_type': 'plant'},
        )
        assert response.status_code == 201, response.text
        return UUID(response.json()['id'])

    return create


def add_entity(db, knowledge, name, **fields):
    entity = Entity(
        organization_id=knowledge.organization_id,
        knowledge_object_id=knowledge.id,
        entity_type='plant',
        canonical_name=name,
        **fields,
    )
    db.add(entity)
    db.flush()
    return entity


@pytest.fixture
def endpoints(db_session, register_org, make_knowledge):
    org = register_org()
    knowledge = db_session.get(KnowledgeObject, make_knowledge(org, 'Merge knowledge'))
    source = add_entity(db_session, knowledge, 'Old label', aliases=['Legacy label'])
    target = add_entity(db_session, knowledge, 'Preferred label', aliases=['Existing alias'])
    return knowledge, source, target


def preview(db, source, target):
    return preview_entity_merge(
        db, source_entity_id=source.id, target_entity_id=target.id,
        organization_id=source.organization_id,
    )


def merge(db, knowledge, source, target, token):
    return merge_entities(
        db,
        source_entity_id=source.id,
        organization_id=knowledge.organization_id,
        actor_user_id=knowledge.owner_user_id,
        request=EntityMergeCreate(
            target_entity_id=target.id,
            preview_token=token,
            confirm_merge=True,
            notes='Reviewed these labels as the same entity.',
        ),
    )


@pytest.mark.parametrize('lock', [False, True])
def test_load_pair_preserves_requested_order(db_session, endpoints, lock):
    knowledge, first, second = endpoints
    source, target = sorted((first, second), key=lambda entity: str(entity.id), reverse=True)
    loaded = _load_pair(
        db_session, source_entity_id=source.id, target_entity_id=target.id,
        organization_id=knowledge.organization_id, lock=lock,
    )
    assert tuple(entity.id for entity in loaded) == (source.id, target.id)


@pytest.mark.parametrize(('case', 'status', 'detail'), [
    ('same', 422, 'Source and target Entities must differ'),
    ('missing_source', 404, 'Entity not found'),
    ('missing_target', 404, 'Entity not found'),
    ('foreign_target', 404, 'Entity not found'),
    ('different_knowledge', 422, 'Entities must belong to the same Knowledge Object'),
    ('merged_source', 409, 'Merged Entities cannot be used as merge endpoints'),
    ('merged_target', 409, 'Merged Entities cannot be used as merge endpoints'),
])
def test_load_pair_rejects_invalid_endpoints(
    db_session, endpoints, register_org, make_knowledge, case, status, detail,
):
    knowledge, source, target = endpoints
    source_id, target_id = source.id, target.id
    if case == 'same':
        target_id = source_id
    elif case == 'missing_source':
        source_id = uuid4()
    elif case == 'missing_target':
        target_id = uuid4()
    elif case in ('foreign_target', 'different_knowledge'):
        org = register_org()
        other = db_session.get(KnowledgeObject, make_knowledge(org, 'Other knowledge'))
        if case == 'foreign_target':
            target_id = add_entity(db_session, other, 'Outside label').id
        else:
            # Create an independent root in the original organization.
            sibling = KnowledgeObject(
                organization_id=knowledge.organization_id,
                owner_user_id=knowledge.owner_user_id,
                canonical_name='Sibling knowledge', slug='sibling-knowledge', object_type='plant',
            )
            db_session.add(sibling)
            db_session.flush()
            target_id = add_entity(db_session, sibling, 'Sibling label').id
    elif case == 'merged_source':
        source.merged_into_entity_id = target.id
    elif case == 'merged_target':
        target.merged_into_entity_id = source.id
    db_session.flush()

    with pytest.raises(HTTPException) as error:
        _load_pair(
            db_session, source_entity_id=source_id, target_entity_id=target_id,
            organization_id=knowledge.organization_id, lock=False,
        )
    assert (error.value.status_code, error.value.detail) == (status, detail)


def test_merge_rejects_stale_preview_and_accepts_fresh_preview(db_session, endpoints):
    knowledge, source, target = endpoints
    before = preview(db_session, source, target)
    target.aliases = ['Existing alias', 'New alias']
    db_session.flush()

    with pytest.raises(HTTPException) as error:
        merge(db_session, knowledge, source, target, before['preview_token'])
    assert error.value.status_code == 409
    assert error.value.detail == 'Entity data changed after preview; request a new preview'
    db_session.refresh(source)
    assert source.merged_into_entity_id is None
    assert db_session.scalar(select(EntityMergeEvent).where(
        EntityMergeEvent.source_entity_id == source.id,
    )) is None

    fresh = preview(db_session, source, target)
    event = merge(db_session, knowledge, source, target, fresh['preview_token'])
    db_session.refresh(source)
    db_session.refresh(target)
    assert source.merged_into_entity_id == target.id
    assert source.merged_by_user_id == knowledge.owner_user_id
    assert source.merged_at is not None
    assert event.source_entity_id == source.id
    assert event.target_entity_id == target.id
    assert event.source_snapshot['canonical_name'] == 'Old label'
    assert event.target_before_snapshot['aliases'] == ['Existing alias', 'New alias']
    assert set(event.target_after_snapshot['aliases']) == {
        'Existing alias', 'New alias', 'Old label', 'Legacy label',
    }
    assert target.aliases == event.target_after_snapshot['aliases']


def test_merge_blocks_conflicting_external_ids(db_session, endpoints):
    knowledge, source, target = endpoints
    source.external_ids = {'registry': 'source-code'}
    target.external_ids = {'registry': 'target-code'}
    db_session.flush()
    current = preview(db_session, source, target)

    with pytest.raises(HTTPException) as error:
        merge(db_session, knowledge, source, target, current['preview_token'])
    assert error.value.status_code == 409
    assert error.value.detail == {
        'message': 'Merge has unresolved identity conflicts',
        'blocking_conflicts': [{
            'kind': 'external_id_conflict', 'namespace': 'registry',
            'source_value': 'source-code', 'target_value': 'target-code',
        }],
    }
    db_session.refresh(source)
    db_session.refresh(target)
    assert source.merged_into_entity_id is None
    assert target.external_ids == {'registry': 'target-code'}
    assert db_session.scalar(select(EntityMergeEvent).where(
        EntityMergeEvent.source_entity_id == source.id,
    )) is None


def test_merge_moves_claim_object_and_preserves_claim_identity(db_session, endpoints):
    knowledge, source, target = endpoints
    subject = add_entity(db_session, knowledge, 'Claim subject')
    claim = Claim(
        organization_id=knowledge.organization_id,
        knowledge_object_id=knowledge.id,
        subject_entity_id=subject.id,
        object_entity_id=source.id,
        predicate='unregistered_merge_test_predicate',
    )
    db_session.add(claim)
    db_session.flush()
    claim_id = claim.id
    current = preview(db_session, source, target)
    event = merge(db_session, knowledge, source, target, current['preview_token'])

    db_session.expire_all()
    persisted = db_session.get(Claim, claim_id)
    assert persisted.subject_entity_id == subject.id
    assert persisted.object_entity_id == target.id
    assert persisted.object_value is None
    assert persisted.predicate == 'unregistered_merge_test_predicate'
    assert event.impact_summary['claims_subject'] == 0
    assert event.impact_summary['claims_object'] == 1
    assert event.impact_summary['claims_total'] == 1


@pytest.mark.parametrize(('source_side', 'initial_status', 'review_expected'), [
    ('subject', RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED, True),
    ('object', RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED, True),
    ('object', RelationshipValidationStatus.REJECTED, False),
    ('subject', RelationshipValidationStatus.SUPERSEDED, False),
    ('object', RelationshipValidationStatus.RECONCILIATION_REQUIRED, False),
])
def test_merge_moves_manual_edge_and_records_only_new_status_transitions(
    db_session, endpoints, source_side, initial_status, review_expected,
):
    knowledge, source, target = endpoints
    other = add_entity(db_session, knowledge, 'Other graph endpoint')
    subject, object_ = (source, other) if source_side == 'subject' else (other, source)
    edge = Relationship(
        organization_id=knowledge.organization_id,
        owner_user_id=knowledge.owner_user_id,
        subject_type=GraphNodeType.ENTITY,
        subject_id=subject.id,
        predicate='contains',
        object_type=GraphNodeType.ENTITY,
        object_id=object_.id,
        validation_status=initial_status,
    )
    db_session.add(edge)
    db_session.flush()
    current = preview(db_session, source, target)
    event = merge(db_session, knowledge, source, target, current['preview_token'])

    db_session.refresh(edge)
    expected_subject, expected_object = (target, other) if source_side == 'subject' else (other, target)
    assert (edge.subject_id, edge.object_id) == (expected_subject.id, expected_object.id)
    assert edge.source_claim_id is None
    assert event.impact_summary['manual_relationships_retargeted'] == 1
    reviews = db_session.scalars(select(RelationshipReviewEvent).where(
        RelationshipReviewEvent.relationship_id == edge.id,
    )).all()
    if review_expected:
        assert edge.validation_status == RelationshipValidationStatus.RECONCILIATION_REQUIRED
        assert len(reviews) == 1
        assert reviews[0].from_status == initial_status
        assert reviews[0].to_status == edge.validation_status
        assert reviews[0].actor_user_id == knowledge.owner_user_id
    else:
        assert edge.validation_status == initial_status
        assert reviews == []
