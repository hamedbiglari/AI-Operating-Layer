"""Pydantic contracts for Relationship."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.graph.relationship_predicates import validate_relationship_endpoints, validate_relationship_predicate
from app.models.enums import (
    GraphNodeType,
    RelationshipOrigin,
    RelationshipStatus,
    RelationshipValidationStatus,
)


class RelationshipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    subject_type: GraphNodeType
    subject_id: uuid.UUID
    predicate: str
    object_type: GraphNodeType
    object_id: uuid.UUID
    confidence: float | None
    source_id: uuid.UUID | None
    source_claim_id: uuid.UUID | None = None
    status: RelationshipStatus
    origin: RelationshipOrigin
    validation_status: RelationshipValidationStatus
    created_at: datetime
    updated_at: datetime


class RelationshipCreate(BaseModel):
    subject_type: GraphNodeType
    subject_id: uuid.UUID
    predicate: str = Field(min_length=1, max_length=200)
    object_type: GraphNodeType
    object_id: uuid.UUID
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_id: uuid.UUID | None = None

    @field_validator("predicate")
    @classmethod
    def predicate_must_be_registered(cls, value: str) -> str:
        error = validate_relationship_predicate(value)
        if error:
            raise ValueError(error)
        return value

    @model_validator(mode="after")
    def endpoint_types_must_be_compatible(self) -> "RelationshipCreate":
        error = validate_relationship_endpoints(
            self.predicate,
            self.subject_type,
            self.subject_id,
            self.object_type,
            self.object_id,
        )
        if error:
            raise ValueError(error)
        return self


class RelationshipUpdate(BaseModel):
    confidence: float | None = Field(default=None, ge=0, le=1)
    status: RelationshipStatus | None = None


class RelationshipReviewCreate(BaseModel):
    to_status: RelationshipValidationStatus
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("notes")
    @classmethod
    def normalize_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class RelationshipReviewEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    relationship_id: uuid.UUID
    from_status: RelationshipValidationStatus
    to_status: RelationshipValidationStatus
    actor_user_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class RelationshipPredicateEndpointPair(BaseModel):
    subject_node_type: GraphNodeType
    object_node_type: GraphNodeType


class RelationshipPredicateDefinitionRead(BaseModel):
    id: str
    label: str
    description: str
    allowed_subject_node_types: list[GraphNodeType]
    allowed_object_node_types: list[GraphNodeType]
    allowed_endpoint_pairs: list[RelationshipPredicateEndpointPair]
    directionality: Literal["directed", "symmetric"]
    causal: bool
    evidence_requirement: Literal[
        "source_reference_recommended",
        "verified_supporting_evidence_and_human_review",
    ]
    inference_allowed: bool
    display_style: Literal["solid", "dashed", "dotted"]
    validation_rules: list[str]
    creation_enabled: bool
    disabled_reason: str | None


class RelationshipPredicateRegistryRead(BaseModel):
    registry_version: str
    items: list[RelationshipPredicateDefinitionRead]


class KnowledgePathNode(BaseModel):
    node_type: GraphNodeType
    node_id: uuid.UUID


class KnowledgePathStep(BaseModel):
    relationship_id: uuid.UUID
    traversal_direction: Literal["forward", "reverse"]
    source: KnowledgePathNode
    predicate: str
    target: KnowledgePathNode
    status: RelationshipStatus
    origin: RelationshipOrigin
    validation_status: RelationshipValidationStatus
    source_claim_id: uuid.UUID | None = None
    confidence: float | None
    evidence_count: int
    supporting_count: int
    opposing_count: int


class KnowledgePathRead(BaseModel):
    nodes: list[KnowledgePathNode]
    steps: list[KnowledgePathStep]
    length: int


class KnowledgeNodeSearchRead(BaseModel):
    node_type: GraphNodeType
    node_id: uuid.UUID
    canonical_name: str
    subtype: str
    parent_knowledge_object_id: uuid.UUID | None
    language: str


class KnowledgeNeighborhoodRead(BaseModel):
    root: KnowledgeNodeSearchRead
    nodes: list[KnowledgeNodeSearchRead]
    relationships: list[RelationshipRead]
    total: int
    limit: int
    offset: int


class KnowledgeGraphAuditSummaryRead(BaseModel):
    """Tenant-scoped inventory counts; these are not scientific quality scores."""

    total_relationships: int
    recorded_relationships: int
    disputed_relationships: int
    superseded_relationships: int
    without_source_reference: int
    relationships_with_evidence: int
    relationships_without_evidence: int
    supporting_evidence_links: int
    contradicting_evidence_links: int
    mixed_evidence_links: int
    neutral_evidence_links: int
