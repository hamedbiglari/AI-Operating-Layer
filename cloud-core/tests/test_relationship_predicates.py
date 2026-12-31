from app.graph.relationship_predicates import (
    list_relationship_predicate_payloads,
    validate_relationship_endpoints,
    validate_relationship_predicate,
)
from app.models.enums import GraphNodeType


def test_registry_lists_governed_metadata_and_disabled_causal_predicates():
    payloads = {item["id"]: item for item in list_relationship_predicate_payloads()}

    assert payloads
    assert payloads["contains"]["creation_enabled"] is True
    assert payloads["contains"]["inference_allowed"] is False
    assert payloads["causes"]["causal"] is True
    assert payloads["causes"]["creation_enabled"] is False
    assert payloads["causes"]["evidence_requirement"] == "verified_supporting_evidence_and_human_review"


def test_unknown_predicates_and_disabled_causal_predicates_are_rejected():
    unknown = validate_relationship_predicate("invented_by_model")
    causal = validate_relationship_predicate(
        "causes", GraphNodeType.ENTITY, GraphNodeType.ENTITY,
    )

    assert unknown is not None and "not registered" in unknown
    assert causal is not None and "disabled" in causal


def test_endpoint_type_rules_and_self_reference_are_enforced():
    assert validate_relationship_endpoints(
        "contains", GraphNodeType.KNOWLEDGE_OBJECT, "topic-1", GraphNodeType.ENTITY, "entity-1",
    ) is None
    invalid_pair = validate_relationship_endpoints(
        "contains", GraphNodeType.KNOWLEDGE_OBJECT, "topic-1",
        GraphNodeType.KNOWLEDGE_OBJECT, "topic-2",
    )
    self_edge = validate_relationship_endpoints(
        "different_from", GraphNodeType.ENTITY, "entity-1", GraphNodeType.ENTITY, "entity-1",
    )
    reflexive_related = validate_relationship_endpoints(
        "related_to", GraphNodeType.ENTITY, "entity-1", GraphNodeType.ENTITY, "entity-1",
    )

    assert invalid_pair is not None and "does not allow" in invalid_pair
    assert self_edge is not None and "cannot connect a node to itself" in self_edge
    assert reflexive_related is None
