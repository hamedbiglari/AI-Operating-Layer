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






def test_neighborhood_merged_entity_branch_reports_final_target(db_session, graph, monkeypatch):
    topic, root, intermediate, target = graph
    root.merged_into_entity_id = intermediate.id
    intermediate.merged_into_entity_id = target.id
    db_session.flush()
    monkeypatch.setattr(service, '_resolve_and_check_node', lambda *args, **kwargs: None)

    with pytest.raises(HTTPException) as error:
        service.get_knowledge_neighborhood(
            db_session, node_type=ENTITY, node_id=root.id, limit=1, offset=0, **_scope(topic),
        )

    _assert_http(error, 409, {
        'message': 'Entity was merged',
        'merged_into_entity_id': str(target.id),
    })




def test_topic_neighborhood_retains_edge_to_merged_entity_but_omits_merged_node(db_session, graph):
    topic, root, neighbor, _ = graph
    historical_edge = _edge(topic, root, topic, object_type=TOPIC)
    current_edge = _edge(topic, neighbor, topic, object_type=TOPIC)
    db_session.add_all([historical_edge, current_edge])
    root.merged_into_entity_id = neighbor.id
    db_session.flush()

    page = service.get_knowledge_neighborhood(
        db_session, node_type=TOPIC, node_id=topic.id, limit=10, offset=0, **_scope(topic),
    )

    assert (page.root.node_type, page.root.node_id, page.root.subtype) == (
        TOPIC, topic.id, topic.object_type,
    )
    assert page.root.parent_knowledge_object_id is None
    assert page.total == 2
    assert {edge.id: edge.subject_id for edge in page.relationships} == {
        historical_edge.id: root.id, current_edge.id: neighbor.id,
    }
    assert [(node.node_type, node.node_id, node.parent_knowledge_object_id) for node in page.nodes] == [
        (ENTITY, neighbor.id, topic.id),
    ]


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
