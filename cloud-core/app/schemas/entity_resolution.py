"""Contracts for reviewing KTP Entity-resolution suggestions."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EntityResolutionDecisionCreate(BaseModel):
    local_id: str = Field(min_length=1, max_length=120)
    role: Literal["subject", "object_entity"]
    candidate_entity_id: UUID
    decision: Literal["confirmed_match", "rejected_match"]
    notes: str = Field(min_length=1, max_length=2000)

    @field_validator("local_id", "notes")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A non-blank value is required")
        return value


class EntityResolutionNewEntityCreate(BaseModel):
    local_id: str = Field(min_length=1, max_length=120)
    role: Literal["subject", "object_entity"]
    entity_type: str = Field(default="unclassified", min_length=1, max_length=100)
    notes: str = Field(min_length=1, max_length=2000)

    model_config = ConfigDict(extra="forbid")

    @field_validator("local_id", "entity_type", "notes")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A non-blank value is required")
        return value


class ApplyEntityResolutionsIn(BaseModel):
    decision_ids: list[UUID] = Field(min_length=1, max_length=100)

    @field_validator("decision_ids")
    @classmethod
    def unique_decisions(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("Duplicate decision IDs are not allowed")
        return value


class EntityResolutionDecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    package_id: UUID
    knowledge_object_id: UUID
    local_id: str
    role: str
    unknown_name: str
    candidate_entity_id: UUID
    suggestion_snapshot: dict
    decision: str
    notes: str
    reviewer_user_id: UUID | None
    created_at: datetime
    updated_at: datetime


class EntityResolutionReviewEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    decision_id: UUID
    from_decision: str | None
    to_decision: str
    actor_user_id: UUID | None
    notes: str
    created_at: datetime
    updated_at: datetime
