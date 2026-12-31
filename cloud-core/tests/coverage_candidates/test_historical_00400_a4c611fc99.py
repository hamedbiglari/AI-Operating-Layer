from uuid import UUID, uuid4

from app.models.relationship import Relationship
from app.services.knowledge_graph_version_service import relationship_topic_ids
from tests.test_knowledge_schema import _topic
from tests.test_knowledge_tenant_isolation import _create_entity
from tests.test_v4_context_synthesis import _topic_with_claims


def _entity_topic(client, org):
    topic = _topic(client, org, "Botany")
    entity = _create_entity(client, org["headers"], topic["id"])
    return UUID(entity["id"]), UUID(topic["id"])


def test_relationship_topic_ids_collects_claim_and_direct_knowledge_objects(db_session, client, register_org):
    org = register_org()
    topic, claims = _topic_with_claims(client, org["headers"], db_session, n=1, contested=0)
    claim_id, claim_topic = UUID(claims[0]["id"]), UUID(topic["id"])
    subject_topic = UUID(_topic(client, org, "Subject")["id"])
    object_topic = UUID(_topic(client, org, "Object")["id"])

    row = Relationship(
        source_claim_id=claim_id,
        subject_type='knowledge_object',
        subject_id=subject_topic,
        object_type='knowledge_object',
        object_id=object_topic,
    )

    assert relationship_topic_ids(db_session, row) == {
        claim_topic,
        subject_topic,
        object_topic,
    }


def test_relationship_topic_ids_ignores_missing_claim_and_unknown_node_types(db_session):
    row = Relationship(
        source_claim_id=uuid4(),
        subject_type='claim',
        subject_id=uuid4(),
        object_type='evidence',
        object_id=uuid4(),
    )

    assert relationship_topic_ids(db_session, row) == set()


def test_relationship_topic_ids_resolves_entity_topics_and_skips_missing_entities(db_session, client, register_org):
    entity_id, entity_topic = _entity_topic(client, register_org())
    missing_entity_id = uuid4()

    row = Relationship(
        source_claim_id=None,
        subject_type='entity',
        subject_id=entity_id,
        object_type='entity',
        object_id=missing_entity_id,
    )

    assert relationship_topic_ids(db_session, row) == {entity_topic}


def test_relationship_topic_ids_combines_entity_and_knowledge_object_nodes(db_session, client, register_org):
    org = register_org()
    entity_id, entity_topic = _entity_topic(client, org)
    knowledge_object_topic = UUID(_topic(client, org, "Related")["id"])

    row = Relationship(
        source_claim_id=None,
        subject_type='entity',
        subject_id=entity_id,
        object_type='knowledge_object',
        object_id=knowledge_object_topic,
    )

    assert relationship_topic_ids(db_session, row) == {
        entity_topic,
        knowledge_object_topic,
    }
