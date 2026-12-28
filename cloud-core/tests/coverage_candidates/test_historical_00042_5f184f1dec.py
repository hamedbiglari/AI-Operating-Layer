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


@pytest.mark.parametrize('node_type,index', [(ENTITY, 1), (TOPIC, 0)])
def test_resolve_checks_existence_tenant_and_owner(db_session, graph, make_topic, node_type, index):
    topic = graph[0]
    foreign = make_topic()
    node_id = graph[index].id
    assert service._resolve_and_check_node(
        db_session, node_type=node_type, node_id=node_id, **_scope(topic),
    ) is None

    for organization_id, user_id, requested_id in (
        (topic.organization_id, topic.owner_user_id, uuid4()),
        (foreign.organization_id, topic.owner_user_id, node_id),
        (topic.organization_id, foreign.owner_user_id, node_id),
    ):
        with pytest.raises(HTTPException) as error:
            service._resolve_and_check_node(
                db_session, node_type=node_type, node_id=requested_id,
                organization_id=organization_id, user_id=user_id,
            )
        _assert_http(error, 404, f'{node_type.value} not found')


def test_resolve_and_neighborhood_report_final_entity_merge_target(db_session, graph):
    topic, root, intermediate, target = graph
    root.merged_into_entity_id = intermediate.id
    intermediate.merged_into_entity_id = target.id
    db_session.flush()
    args = dict(node_type=ENTITY, node_id=root.id, **_scope(topic))
    expected = {'message': 'Entity was merged', 'merged_into_entity_id': str(target.id)}

    with pytest.raises(HTTPException) as error:
        service._resolve_and_check_node(db_session, **args)
    _assert_http(error, 409, expected)
    with pytest.raises(HTTPException) as error:
        service.get_knowledge_neighborhood(db_session, limit=1, offset=0, **args)
    _assert_http(error, 409, expected)
    page = service.get_knowledge_neighborhood(
        db_session, limit=1, offset=0, **{**args, 'node_id': target.id},
    )
    assert page.root.node_id == target.id
    assert page.total == 0
    assert page.nodes == page.relationships == []


def test_neighborhood_pages_both_directions_and_excludes_unowned_edges(db_session, graph):
    topic, root, neighbor, spare = graph
    incoming = _edge(topic, neighbor, root)
    outgoing = _edge(topic, root, topic, object_type=TOPIC)
    hidden = _edge(topic, root, spare)
    hidden.owner_user_id = None
    db_session.add_all([incoming, outgoing, hidden])
    db_session.flush()

    expected = {incoming.id: (ENTITY, neighbor.id), outgoing.id: (TOPIC, topic.id)}
    order = sorted(expected)
    for offset in range(3):
        page = service.get_knowledge_neighborhood(
            db_session, node_type=ENTITY, node_id=root.id, limit=1, offset=offset, **_scope(topic),
        )
        assert (page.root.node_id, page.root.node_type, page.root.parent_knowledge_object_id) == (
            root.id, ENTITY, topic.id,
        )
        assert (page.total, page.limit, page.offset) == (2, 1, offset)
        assert [edge.id for edge in page.relationships] == order[offset:offset + 1]
        assert [(node.node_type, node.node_id) for node in page.nodes] == [
            expected[edge_id] for edge_id in order[offset:offset + 1]
        ]


def _paths(db, topic, start, target, *, depth=3, max_paths=5, source_type=ENTITY, target_type=ENTITY):
    return service.find_knowledge_paths(
        db, source_type=source_type, source_id=start.id, target_type=target_type,
        target_id=target.id, max_depth=depth, max_paths=max_paths, **_scope(topic),
    )


def test_paths_to_same_typed_node_have_zero_steps(db_session, graph):
    topic, root, _, _ = graph
    paths = _paths(db_session, topic, root, root, depth=0)
    assert len(paths) == 1
    assert paths[0].length == 0
    assert paths[0].steps == []
    assert [(node.node_type, node.node_id) for node in paths[0].nodes] == [(ENTITY, root.id)]


def test_paths_keep_stored_endpoints_and_report_typed_traversal_and_evidence(db_session, graph):
    topic, root, neighbor, _ = graph
    first = _edge(topic, root, neighbor)
    second = _edge(topic, neighbor, topic, object_type=TOPIC)
    db_session.add_all([first, second])
    db_session.flush()
    evidence = _evidence(db_session, topic)
    service.attach_relationship_evidence(
        db_session, relationship_id=first.id, evidence_id=evidence.id,
        relation=EvidenceRelation.SUPPORTS, notes=None, **_actor(topic),
    )

    assert _paths(db_session, topic, root, topic, target_type=TOPIC, depth=1) == []
    forward, = _paths(db_session, topic, root, topic, target_type=TOPIC, max_paths=1)
    assert forward.length == 2
    assert [(node.node_type, node.node_id) for node in forward.nodes] == [
        (ENTITY, root.id), (ENTITY, neighbor.id), (TOPIC, topic.id),
    ]
    assert [step.relationship_id for step in forward.steps] == [first.id, second.id]
    assert [step.traversal_direction for step in forward.steps] == ['forward', 'forward']
    assert [(step.evidence_count, step.supporting_count, step.opposing_count) for step in forward.steps] == [
        (1, 1, 0), (0, 0, 0),
    ]
    reverse, = _paths(db_session, topic, topic, root, source_type=TOPIC)
    assert [node.node_id for node in reverse.nodes] == [topic.id, neighbor.id, root.id]
    assert [step.traversal_direction for step in reverse.steps] == ['reverse', 'reverse']
    assert (reverse.steps[0].source.node_id, reverse.steps[0].target.node_id) == (neighbor.id, topic.id)
    assert reverse.steps[0].predicate == second.predicate


def test_path_search_rejects_degree_above_500(db_session, graph):
    topic, root, _, target = graph
    leaves = [_entity(topic, f'Leaf {index}') for index in range(501)]
    db_session.add_all(leaves)
    db_session.flush()
    db_session.add_all([_edge(topic, root, leaf) for leaf in leaves[:500]])
    db_session.flush()
    assert _paths(db_session, topic, root, target, depth=1) == []

    db_session.add(_edge(topic, root, leaves[-1]))
    db_session.flush()
    with pytest.raises(HTTPException) as error:
        _paths(db_session, topic, root, target, depth=1)
    _assert_http(error, 422, 'Node degree exceeds the path-search limit; narrow the graph scope')


def test_path_search_bounds_total_work_on_low_degree_graph(db_session, graph):
    topic, root, _, target = graph
    cluster = [root, *[_entity(topic, f'Cluster node {index}') for index in range(18)]]
    db_session.add_all(cluster[1:])
    db_session.flush()
    db_session.add_all([_edge(topic, left, right) for left, right in combinations(cluster, 2)])
    db_session.flush()

    # Every node in the cluster has degree 18. The target is disconnected.
    assert _paths(db_session, topic, root, target, depth=2) == []
    with pytest.raises(HTTPException) as error:
        _paths(db_session, topic, root, target, depth=3)
    _assert_http(error, 422, 'Path search reached its work limit; narrow the graph scope')


@pytest.mark.parametrize('generated', [False, True])
def test_sync_uses_explicit_provenance_for_legacy_generated_claims(db_session, graph, generated):
    topic = graph[0]
    claim = _claim(db_session, graph, source_generated=generated)
    edge = service.sync_relationship_from_claim(db_session, claim=claim, actor_user_id=topic.owner_user_id)
    if generated:
        assert edge is None
        assert _projection_rows(db_session, claim.id) == []
        assert db_session.get(Claim, claim.id).source_generated is True
        edge = service.sync_relationship_from_claim(
            db_session, claim=claim, actor_user_id=topic.owner_user_id, origin=RelationshipOrigin.EXTRACTED,
        )
        assert edge.origin == RelationshipOrigin.EXTRACTED
    else:
        assert edge.origin == RelationshipOrigin.USER_ASSERTED
    assert (edge.owner_user_id, edge.source_claim_id, edge.validation_status) == (
        topic.owner_user_id, claim.id, Review.CANDIDATE,
    )
    assert [row.id for row in _projection_rows(db_session, claim.id)] == [edge.id]


def test_sync_rejects_wrong_actor_and_conflicting_projection_owner(db_session, graph, make_topic):
    topic, root, neighbor, _ = graph
    outsider = make_topic().owner_user_id
    claim = _claim(db_session, graph)
    with pytest.raises(HTTPException) as error:
        service.sync_relationship_from_claim(db_session, claim=claim, actor_user_id=outsider)
    _assert_http(error, 404, 'Knowledge object not found')
    assert _projection_rows(db_session, claim.id) == []

    edge = _edge(topic, root, neighbor, source_claim_id=claim.id)
    edge.owner_user_id = outsider
    db_session.add(edge)
    db_session.flush()
    with pytest.raises(HTTPException) as error:
        service.sync_relationship_from_claim(db_session, claim=claim, actor_user_id=topic.owner_user_id)
    _assert_http(error, 404, 'Relationship not found')
    db_session.refresh(edge)
    assert edge.owner_user_id == outsider
    assert _review_events(db_session, edge.id) == []


def test_sync_refuses_claim_under_ownerless_topic(db_session, graph):
    topic = graph[0]
    claim = _claim(db_session, graph)
    topic.owner_user_id = None
    db_session.flush()
    with pytest.raises(HTTPException) as error:
        service.sync_relationship_from_claim(db_session, claim=claim, actor_user_id=None)
    _assert_http(error, 404, 'Knowledge object not found')
    assert _projection_rows(db_session, claim.id) == []


def test_sync_retires_idempotently_and_reactivates_same_projection(db_session, graph):
    topic, _, neighbor, _ = graph
    claim = _claim(db_session, graph, object_entity_id=None, object_value='A literal value')

    def sync():
        return service.sync_relationship_from_claim(db_session, claim=claim, actor_user_id=topic.owner_user_id)

    assert sync() is None
    assert _projection_rows(db_session, claim.id) == []
    claim.object_entity_id, claim.object_value = neighbor.id, None
    edge_id = sync().id
    claim.object_entity_id, claim.object_value = None, 'A revised literal'
    for _ in range(2):
        edge = sync()
        assert (edge.id, edge.status, edge.validation_status) == (
            edge_id, RelationshipStatus.DEPRECATED, Review.SUPERSEDED,
        )
    assert _review_events(db_session, edge_id) == [(Review.CANDIDATE, Review.SUPERSEDED)]

    claim.object_entity_id, claim.object_value = neighbor.id, None
    edge = sync()
    db_session.flush()
    db_session.refresh(edge)
    assert (edge.id, edge.status, edge.validation_status, edge.object_id) == (
        edge_id, RelationshipStatus.ACTIVE, Review.CANDIDATE, neighbor.id,
    )
    assert (Review.SUPERSEDED, Review.CANDIDATE) in _review_events(db_session, edge_id)
    assert [row.id for row in _projection_rows(db_session, claim.id)] == [edge_id]


@pytest.mark.parametrize('terminal_status', [ClaimStatus.REJECTED, ClaimStatus.DEPRECATED])
def test_sync_deprecates_existing_projection_and_records_rejection_once(db_session, graph, terminal_status):
    topic = graph[0]
    claim = _claim(db_session, graph)

    def sync():
        return service.sync_relationship_from_claim(db_session, claim=claim, actor_user_id=topic.owner_user_id)

    edge_id = sync().id
    claim.status = terminal_status
    for _ in range(2):
        edge = sync()
        db_session.flush()
        db_session.refresh(edge)
        assert (edge.id, edge.status, edge.validation_status) == (
            edge_id, RelationshipStatus.DEPRECATED, Review.REJECTED,
        )
    assert _review_events(db_session, edge_id) == [(Review.CANDIDATE, Review.REJECTED)]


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


def test_attach_requires_visible_evidence_and_reopens_validation_once(db_session, graph, make_topic):
    topic, root, neighbor, _ = graph
    outsider = make_topic()
    edge = _edge(topic, root, neighbor, validation_status=Review.VALIDATED)
    db_session.add(edge)
    evidence = _evidence(db_session, topic)
    foreign = _evidence(db_session, outsider)
    same_tenant_foreign_owner = _evidence(db_session, topic)
    db_session.get(Source, same_tenant_foreign_owner.source_id).owner_user_id = outsider.owner_user_id
    db_session.flush()

    def attach(evidence_id, relation):
        return service.attach_relationship_evidence(
            db_session, relationship_id=edge.id, evidence_id=evidence_id, relation=relation,
            notes='Compare with the graph assertion', **_actor(topic),
        )

    for inaccessible in (foreign, same_tenant_foreign_owner):
        with pytest.raises(HTTPException) as error:
            attach(inaccessible.id, EvidenceRelation.SUPPORTS)
        _assert_http(error, 404, 'Evidence not found')
    assert _evidence_links(db_session, edge.id) == []
    assert _review_events(db_session, edge.id) == []
    assert edge.validation_status == Review.VALIDATED

    link = attach(evidence.id, EvidenceRelation.CONTRADICTS)
    with pytest.raises(HTTPException) as error:
        attach(evidence.id, EvidenceRelation.SUPPORTS)
    _assert_http(error, 409, 'Evidence is already linked to this relationship')
    db_session.expire_all()
    stored, = _evidence_links(db_session, edge.id)
    assert (stored.id, stored.evidence_id, stored.relation, stored.notes) == (
        link.id, evidence.id, EvidenceRelation.CONTRADICTS, 'Compare with the graph assertion',
    )
    assert evidence.status == EvidenceStatus.DRAFT
    assert edge.validation_status == Review.EVIDENCE_REVIEW_REQUIRED
    assert _review_events(db_session, edge.id) == [(Review.VALIDATED, Review.EVIDENCE_REVIEW_REQUIRED)]


def test_review_hides_unowned_edges_and_rejects_invalid_transitions_and_missing_notes(db_session, graph, make_topic):
    topic, root, neighbor, _ = graph
    outsider = make_topic().owner_user_id
    edge = _edge(topic, root, neighbor, validation_status=Review.CANDIDATE)
    db_session.add(edge)
    db_session.flush()
    scope = _actor(topic)

    with pytest.raises(HTTPException) as error:
        service.create_relationship_review(
            db_session, relationship_id=edge.id, to_status=Review.EVIDENCE_REVIEW_REQUIRED,
            notes='Request review', **{**scope, 'actor_user_id': outsider},
        )
    _assert_http(error, 404, 'Relationship not found')

    with pytest.raises(HTTPException) as error:
        service.create_relationship_review(
            db_session, relationship_id=edge.id, to_status=Review.VALIDATED, notes='Too early', **scope,
        )
    _assert_http(error, 409, 'Relationship review cannot move from candidate to validated')

    for notes in (None, ''):
        with pytest.raises(HTTPException) as error:
            service.create_relationship_review(
                db_session, relationship_id=edge.id, to_status=Review.EVIDENCE_REVIEW_REQUIRED,
                notes=notes, **scope,
            )
        _assert_http(error, 422, 'A review note is required for every relationship review transition')
    assert _review_events(db_session, edge.id) == []
    db_session.refresh(edge)
    assert edge.validation_status == Review.CANDIDATE

    event = service.create_relationship_review(
        db_session, relationship_id=edge.id, to_status=Review.EVIDENCE_REVIEW_REQUIRED,
        notes='Check the underlying evidence', **scope,
    )
    db_session.refresh(edge)
    assert edge.validation_status == Review.EVIDENCE_REVIEW_REQUIRED
    assert (event.relationship_id, event.actor_user_id, event.notes) == (
        edge.id, topic.owner_user_id, 'Check the underlying evidence',
    )
    assert _review_events(db_session, edge.id) == [(Review.CANDIDATE, Review.EVIDENCE_REVIEW_REQUIRED)]


def test_review_requires_verified_human_reviewed_support(db_session, graph):
    topic, root, neighbor, _ = graph
    edge = _edge(topic, root, neighbor, validation_status=Review.EVIDENCE_REVIEW_REQUIRED)
    db_session.add(edge)
    evidence = _evidence(db_session, topic)
    service.attach_relationship_evidence(
        db_session, relationship_id=edge.id, evidence_id=evidence.id,
        relation=EvidenceRelation.SUPPORTS, notes=None, **_actor(topic),
    )
    args = dict(relationship_id=edge.id, to_status=Review.VALIDATED, notes='Checked the study', **_actor(topic))

    for evidence_status in (EvidenceStatus.DRAFT, EvidenceStatus.VERIFIED):
        evidence.status = evidence_status
        with pytest.raises(HTTPException) as error:
            service.create_relationship_review(db_session, **args)
        _assert_http(error, 422, 'Validation requires linked supporting evidence that is verified and human-reviewed')
        assert edge.validation_status == Review.EVIDENCE_REVIEW_REQUIRED
    assert _review_events(db_session, edge.id) == []

    evidence.human_reviewed = True
    event = service.create_relationship_review(db_session, **args)
    db_session.refresh(edge)
    assert edge.validation_status == Review.VALIDATED
    assert (event.from_status, event.to_status) == (Review.EVIDENCE_REVIEW_REQUIRED, Review.VALIDATED)
