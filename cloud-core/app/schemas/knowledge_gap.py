"""Pydantic contracts for KnowledgeGap."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import GapPriority, GapRecommendedAction, GapStatus, GapType


class KnowledgeGapRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    knowledge_object_id: uuid.UUID
    source_evidence_conflict_id: uuid.UUID | None = None
    knowledge_object_name: str | None = None
    gap_type: GapType
    description: str
    reason: str | None = None
    existing_evidence: str | None = None
    missing_evidence: str | None = None
    suggested_resolution: str | None = None
    resolution_history: list = []
    priority: GapPriority
    status: GapStatus
    recommended_action: GapRecommendedAction | None
    created_at: datetime
    updated_at: datetime


class KnowledgeGapCreate(BaseModel):
    knowledge_object_id: uuid.UUID
    gap_type: GapType
    description: str = Field(min_length=1)
    reason: str | None = None
    existing_evidence: str | None = None
    missing_evidence: str | None = None
    suggested_resolution: str | None = None
    priority: GapPriority = GapPriority.MEDIUM
    recommended_action: GapRecommendedAction | None = None


class KnowledgeGapUpdate(BaseModel):
    description: str | None = Field(default=None, min_length=1)
    reason: str | None = None
    existing_evidence: str | None = None
    missing_evidence: str | None = None
    suggested_resolution: str | None = None
    resolution_note: str | None = None
    priority: GapPriority | None = None
    status: GapStatus | None = None
    recommended_action: GapRecommendedAction | None = None
