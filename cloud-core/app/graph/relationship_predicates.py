"""Versioned, governed vocabulary for relationships supported by AIOL today.

The database column intentionally remains a varchar so the vocabulary can
grow without a PostgreSQL enum migration. New writes are restricted to this
registry; existing unknown values remain readable for safe legacy handling.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.models.enums import GraphNodeType


Directionality = Literal["directed", "symmetric"]
DisplayStyle = Literal["solid", "dashed", "dotted"]
EvidenceRequirement = Literal[
    "source_reference_recommended",
    "verified_supporting_evidence_and_human_review",
]

REGISTRY_VERSION = "1.0.0"

_ENTITY = GraphNodeType.ENTITY
_KNOWLEDGE = GraphNodeType.KNOWLEDGE_OBJECT
_ALL_PAIRS = (
    (_ENTITY, _ENTITY),
    (_ENTITY, _KNOWLEDGE),
    (_KNOWLEDGE, _ENTITY),
    (_KNOWLEDGE, _KNOWLEDGE),
)
_SAME_TYPE_PAIRS = ((_ENTITY, _ENTITY), (_KNOWLEDGE, _KNOWLEDGE))
_ENTITY_PAIRS = ((_ENTITY, _ENTITY),)
_CONTAINS_PAIRS = ((_ENTITY, _ENTITY), (_KNOWLEDGE, _ENTITY))
_ENTITY_OR_ROOT_TO_ENTITY = _CONTAINS_PAIRS
_ENTITY_TO_ENTITY_OR_ROOT = ((_ENTITY, _ENTITY), (_ENTITY, _KNOWLEDGE))


@dataclass(frozen=True)
class RelationshipPredicateDefinition:
    id: str
    label: str
    description: str
    allowed_endpoint_pairs: tuple[tuple[GraphNodeType, GraphNodeType], ...]
    directionality: Directionality = "directed"
    causal: bool = False
    evidence_requirement: EvidenceRequirement = "source_reference_recommended"
    inference_allowed: bool = False
    display_style: DisplayStyle = "solid"
    validation_rules: tuple[str, ...] = (
        "subject_and_object_types_must_match_an_allowed_endpoint_pair",
    )
    creation_enabled: bool = True
    disabled_reason: str | None = None
    allow_self_reference: bool = False

    def as_payload(self) -> dict[str, object]:
        pairs = [
            {"subject_node_type": subject.value, "object_node_type": object_.value}
            for subject, object_ in self.allowed_endpoint_pairs
        ]
        rules = list(self.validation_rules)
        if not self.allow_self_reference:
            rules.append("subject_and_object_must_not_be_the_same_node")
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "allowed_subject_node_types": sorted({pair["subject_node_type"] for pair in pairs}),
            "allowed_object_node_types": sorted({pair["object_node_type"] for pair in pairs}),
            "allowed_endpoint_pairs": pairs,
            "directionality": self.directionality,
            "causal": self.causal,
            "evidence_requirement": self.evidence_requirement,
            "inference_allowed": self.inference_allowed,
            "display_style": self.display_style,
            "validation_rules": rules,
            "creation_enabled": self.creation_enabled,
            "disabled_reason": self.disabled_reason,
        }


def _definition(
    predicate_id: str,
    label: str,
    description: str,
    pairs: tuple[tuple[GraphNodeType, GraphNodeType], ...],
    *,
    directionality: Directionality = "directed",
    display_style: DisplayStyle = "solid",
    allow_self_reference: bool = False,
) -> RelationshipPredicateDefinition:
    return RelationshipPredicateDefinition(
        id=predicate_id,
        label=label,
        description=description,
        allowed_endpoint_pairs=pairs,
        directionality=directionality,
        display_style=display_style,
        allow_self_reference=allow_self_reference,
    )


def _causal(predicate_id: str, label: str, description: str) -> RelationshipPredicateDefinition:
    return RelationshipPredicateDefinition(
        id=predicate_id,
        label=label,
        description=description,
        allowed_endpoint_pairs=_ALL_PAIRS,
        directionality="directed",
        causal=True,
        evidence_requirement="verified_supporting_evidence_and_human_review",
        inference_allowed=False,
        display_style="dashed",
        validation_rules=(
            "subject_and_object_types_must_match_an_allowed_endpoint_pair",
            "causal_relationship_requires_verified_supporting_evidence",
            "causal_relationship_requires_human_review",
        ),
        creation_enabled=False,
        disabled_reason=(
            "Causal relationships are disabled until verified supporting evidence "
            "and human review can be recorded and enforced."
        ),
    )


_definitions = (
    _definition("is_a", "Is a", "The subject is a subtype or kind of the object.", _SAME_TYPE_PAIRS),
    _definition("instance_of", "Instance of", "The subject is an instance of the object.", _ENTITY_PAIRS),
    _definition("part_of", "Part of", "The subject is a component or member of the object.", _ALL_PAIRS),
    _definition("has_part", "Has part", "The subject contains the object as a component.", _ALL_PAIRS),
    _definition("belongs_to", "Belongs to", "The subject belongs to or is classified under the object.", _ENTITY_TO_ENTITY_OR_ROOT),
    _definition(
        "related_to", "Related to", "A recorded non-causal relationship with no stronger registered meaning.",
        _ALL_PAIRS, directionality="symmetric", display_style="dashed", allow_self_reference=True,
    ),
    _definition("similar_to", "Similar to", "The subject is similar to the object; this does not imply identity.", _SAME_TYPE_PAIRS, directionality="symmetric", display_style="dashed"),
    _definition("different_from", "Different from", "The subject is distinct from the object.", _SAME_TYPE_PAIRS, directionality="symmetric", display_style="dotted"),
    _definition("synonym_of", "Synonym of", "The subject is a synonymous label for the object.", _SAME_TYPE_PAIRS, directionality="symmetric"),
    _definition("alias_of", "Alias of", "The subject is an alternate name or identifier for the object.", _SAME_TYPE_PAIRS, directionality="symmetric"),
    _definition("contains", "Contains", "The subject contains the object.", _CONTAINS_PAIRS),
    _definition("composed_of", "Composed of", "The subject is composed of the object.", _ENTITY_OR_ROOT_TO_ENTITY),
    _definition("produced_from", "Produced from", "The subject is produced from the object.", _ENTITY_PAIRS),
    _definition("derived_from", "Derived from", "The subject is derived from the object.", _ENTITY_PAIRS),
    _definition("extracted_from", "Extracted from", "The subject is extracted from the object.", _ENTITY_PAIRS),
    _definition("found_in", "Found in", "The subject has been recorded as occurring in the object.", _ENTITY_PAIRS),
    _definition("associated_with", "Associated with", "The subject is associated with the object; association does not establish causation.", _ALL_PAIRS, directionality="symmetric", display_style="dashed"),
    _definition("correlated_with", "Correlated with", "The subject and object have a reported correlation; this does not establish causation.", _ENTITY_PAIRS, directionality="symmetric", display_style="dashed"),
    _definition("interacts_with", "Interacts with", "The subject and object have a recorded interaction.", _ENTITY_PAIRS, directionality="symmetric"),
    _definition("participates_in", "Participates in", "The subject participates in the object.", _ENTITY_TO_ENTITY_OR_ROOT),
    _definition("involved_in", "Involved in", "The subject is involved in the object.", _ENTITY_TO_ENTITY_OR_ROOT),
    _causal("influences", "Influences", "A potentially causal influence; creation is gated pending causal evidence review."),
    _causal("regulates", "Regulates", "A causal regulatory effect; creation is gated pending causal evidence review."),
    _causal("modulates", "Modulates", "A causal modulation; creation is gated pending causal evidence review."),
    _causal("affects", "Affects", "A potentially causal effect; creation is gated pending causal evidence review."),
    _causal("causes", "Causes", "A direct causal claim; creation is gated pending causal evidence review."),
    _causal("prevents", "Prevents", "A causal prevention claim; creation is gated pending causal evidence review."),
    _causal("inhibits", "Inhibits", "A causal inhibition claim; creation is gated pending causal evidence review."),
    _causal("activates", "Activates", "A causal activation claim; creation is gated pending causal evidence review."),
    _causal("increases", "Increases", "A potentially causal increase; creation is gated pending causal evidence review."),
    _causal("decreases", "Decreases", "A potentially causal decrease; creation is gated pending causal evidence review."),
)

RELATIONSHIP_PREDICATES: dict[str, RelationshipPredicateDefinition] = {
    definition.id: definition for definition in _definitions
}


def list_relationship_predicate_payloads() -> list[dict[str, object]]:
    return [RELATIONSHIP_PREDICATES[key].as_payload() for key in sorted(RELATIONSHIP_PREDICATES)]


def validate_relationship_predicate(
    predicate: str,
    subject_type: GraphNodeType | None = None,
    object_type: GraphNodeType | None = None,
) -> str | None:
    """Return a client-safe validation error, or None if the write is allowed."""
    definition = RELATIONSHIP_PREDICATES.get(predicate)
    if definition is None:
        return (
            f"Relationship predicate '{predicate}' is not registered. "
            "Use GET /api/v1/relationships/predicates to inspect the supported vocabulary."
        )
    if not definition.creation_enabled:
        return definition.disabled_reason or f"Relationship predicate '{predicate}' is disabled."
    if subject_type is not None and object_type is not None:
        if (subject_type, object_type) not in definition.allowed_endpoint_pairs:
            allowed = ", ".join(
                f"{subject.value} -> {object_.value}"
                for subject, object_ in definition.allowed_endpoint_pairs
            )
            return f"Predicate '{predicate}' does not allow {subject_type.value} -> {object_type.value}; allowed: {allowed}."
    return None


def validate_relationship_endpoints(
    predicate: str,
    subject_type: GraphNodeType,
    subject_id: object,
    object_type: GraphNodeType,
    object_id: object,
) -> str | None:
    error = validate_relationship_predicate(predicate, subject_type, object_type)
    if error:
        return error
    definition = RELATIONSHIP_PREDICATES[predicate]
    if subject_type == object_type and subject_id == object_id and not definition.allow_self_reference:
        return f"Predicate '{predicate}' cannot connect a node to itself."
    return None
