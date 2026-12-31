"""Evidence linked specifically to one graph relationship."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EvidenceRelation


class RelationshipEvidenceCreate(BaseModel):
    evidence_id: uuid.UUID
    relation: EvidenceRelation
    notes: str | None = Field(default=None, max_length=2000)


class RelationshipEvidenceUpdate(BaseModel):
    relation: EvidenceRelation | None = None
    notes: str | None = Field(default=None, max_length=2000)


class RelationshipEvidenceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    relationship_id: uuid.UUID
    evidence_id: uuid.UUID
    relation: EvidenceRelation
    notes: str | None
    created_at: datetime
    updated_at: datetime
