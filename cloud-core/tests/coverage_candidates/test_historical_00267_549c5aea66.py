from itertools import combinations
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.claim import Claim
from app.models.entity import Entity
from app.models.enums import (
    ClaimStatus,
    EvidenceRelation,
    EvidenceStatus,
    GraphNodeType,
    RelationshipOrigin,
    RelationshipStatus,
    RelationshipValidationStatus,
)
from app.models.evidence import Evidence
from app.models.knowledge_object import KnowledgeObject
from app.models.relationship import Relationship
from app.models.relationship_evidence import RelationshipEvidence
from app.models.relationship_review_event import RelationshipReviewEvent
from app.models.source import Source
from app.services import relationship_service as service


ENTITY = GraphNodeType.ENTITY
TOPIC = GraphNodeType.KNOWLEDGE_OBJECT
Review = RelationshipValidationStatus


@pytest.fixture
def make_topic(db_session, client, register_org):
    def create():
        org = register_org()
        response = client.post(
            '/api/v1/knowledge',
            headers=org['headers'],
            json={'canonical_name': 'Graph test topic', 'object_type': 'plant'},
        )
        assert response.status_code == 201, response.text
        return db_session.get(KnowledgeObject, UUID(response.json()['id']))

    return create


def _entity(topic, name):
    return Entity(
        id=uuid4(), organization_id=topic.organization_id,
        knowledge_object_id=topic.id, entity_type='concept', canonical_name=name,
    )


@pytest.fixture
def graph(db_session, make_topic):
    topic = make_topic()
    root = _entity(topic, 'Root')
    neighbor = _entity(topic, 'Neighbor')
    spare = _entity(topic, 'Spare')
    db_session.add_all([root, neighbor, spare])
    db_session.flush()
    return topic, root, neighbor, spare


def _scope(topic):
    return {'organization_id': topic.organization_id, 'user_id': topic.owner_user_id}


def _actor(topic):
    return {'organization_id': topic.organization_id, 'actor_user_id': topic.owner_user_id}


def _edge(topic, subject, target, *, object_type=ENTITY, **fields):
    return Relationship(
        id=uuid4(), organization_id=topic.organization_id, owner_user_id=topic.owner_user_id,
        subject_type=ENTITY, subject_id=subject.id, predicate='related_to',
        object_type=object_type, object_id=target.id, **fields,
    )


def _claim(db, graph, **overrides):
    topic, root, neighbor, _ = graph
    fields = {'object_entity_id': neighbor.id, 'predicate': 'related_to', **overrides}
    claim = Claim(
        organization_id=topic.organization_id, knowledge_object_id=topic.id,
        subject_entity_id=root.id, **fields,
    )
    db.add(claim)
    db.flush()
    return claim


def _projection_rows(db, claim_id):
    return db.scalars(select(Relationship).where(Relationship.source_claim_id == claim_id)).all()


def _review_events(db, edge_id):
    events = db.scalars(select(RelationshipReviewEvent).where(
        RelationshipReviewEvent.relationship_id == edge_id,
    )).all()
    return [(event.from_status, event.to_status) for event in events]


def _assert_http(error, status, detail):
    assert (error.value.status_code, error.value.detail) == (status, detail)








def _paths(db, topic, start, target, *, depth=3, max_paths=5, source_type=ENTITY, target_type=ENTITY):
    return service.find_knowledge_paths(
        db, source_type=source_type, source_id=start.id, target_type=target_type,
        target_id=target.id, max_depth=depth, max_paths=max_paths, **_scope(topic),
    )




















def _evidence(db, topic):
    source = Source(
        organization_id=topic.organization_id, owner_user_id=topic.owner_user_id,
        source_type='scientific_paper', title='Fixture study',
    )
    db.add(source)
    db.flush()
    evidence = Evidence(organization_id=topic.organization_id, source_id=source.id, summary='Fixture finding')
    db.add(evidence)
    db.flush()
    return evidence


def _evidence_links(db, edge_id):
    return db.scalars(select(RelationshipEvidence).where(
        RelationshipEvidence.relationship_id == edge_id,
    )).all()




def test_attach_rechecks_source_owner_after_visible_lookup(db_session, graph, make_topic, monkeypatch):
    topic, root, neighbor, _ = graph
    new_owner_id = make_topic().owner_user_id
    edge = _edge(topic, root, neighbor, validation_status=Review.VALIDATED)
    db_session.add(edge)
    evidence = _evidence(db_session, topic)
    lookup = service.get_evidence_or_404

    def lookup_then_transfer_source(db, **kwargs):
        visible = lookup(db, **kwargs)
        source = db.get(Source, visible.source_id)
        source.owner_user_id = new_owner_id
        db.flush()
        return visible

    monkeypatch.setattr(service, 'get_evidence_or_404', lookup_then_transfer_source)
    with pytest.raises(HTTPException) as error:
        service.attach_relationship_evidence(
            db_session, relationship_id=edge.id, evidence_id=evidence.id,
            relation=EvidenceRelation.SUPPORTS, notes=None, **_actor(topic),
        )
    _assert_http(error, 404, 'Evidence not found')
    db_session.refresh(edge)
    assert edge.validation_status == Review.VALIDATED
    assert _evidence_links(db_session, edge.id) == []
    assert _review_events(db_session, edge.id) == []


def test_attach_rolls_back_review_when_insert_conflicts_after_precheck(db_session, graph, monkeypatch):
    topic, root, neighbor, _ = graph
    edge = _edge(topic, root, neighbor, validation_status=Review.VALIDATED)
    db_session.add(edge)
    evidence = _evidence(db_session, topic)
    edge_id = edge.id
    evidence_id = evidence.id
    original = RelationshipEvidence(
        id=uuid4(), organization_id=topic.organization_id, relationship_id=edge_id,
        evidence_id=evidence_id, relation=EvidenceRelation.SUPPORTS, notes='Original link',
    )
    original_id = original.id
    db_session.add(original)
    db_session.commit()

    scalar = db_session.scalar
    missed_duplicates = []

    def scalar_with_stale_precheck(statement, *args, **kwargs):
        result = scalar(statement, *args, **kwargs)
        columns = list(statement.selected_columns)
        if len(columns) == 1 and columns[0].shares_lineage(RelationshipEvidence.__table__.c.id):
            assert result == original_id
            missed_duplicates.append(result)
            return None
        return result

    # Model a stale duplicate read while letting PostgreSQL enforce the real unique constraint.
    with monkeypatch.context() as patch:
        patch.setattr(db_session, 'scalar', scalar_with_stale_precheck)
        with pytest.raises(HTTPException) as error:
            service.attach_relationship_evidence(
                db_session, relationship_id=edge_id, evidence_id=evidence_id,
                relation=EvidenceRelation.CONTRADICTS, notes='Conflicting link', **_actor(topic),
            )
    _assert_http(error, 409, 'Evidence is already linked to this relationship')
    assert missed_duplicates == [original_id]
    assert db_session.is_active
    db_session.expire_all()
    stored, = _evidence_links(db_session, edge_id)
    assert (stored.id, stored.evidence_id, stored.relation, stored.notes) == (
        original_id, evidence_id, EvidenceRelation.SUPPORTS, 'Original link',
    )
    assert db_session.get(Relationship, edge_id).validation_status == Review.VALIDATED
    assert _review_events(db_session, edge_id) == []
