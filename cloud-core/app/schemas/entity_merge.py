"""Contracts for preview-first, auditable Entity merges."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EntityMergePreviewRead(BaseModel):
    source: dict
    target: dict
    impact: dict
    blocking_conflicts: list[dict]
    mergeable: bool
    preview_token: str


class EntityMergeCreate(BaseModel):
    target_entity_id: UUID
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm_merge: Literal[True]
    notes: str = Field(min_length=1, max_length=2000)

    @field_validator("notes")
    @classmethod
    def strip_required_notes(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A non-blank merge note is required")
        return value


class EntityMergeEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    knowledge_object_id: UUID
    source_entity_id: UUID
    target_entity_id: UUID
    actor_user_id: UUID | None
    notes: str
    source_snapshot: dict
    target_before_snapshot: dict
    target_after_snapshot: dict
    impact_summary: dict
    created_at: datetime
    updated_at: datetime
