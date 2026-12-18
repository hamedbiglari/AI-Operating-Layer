"""Read contracts for immutable graph revisions and comparisons."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class KnowledgeGraphVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    knowledge_object_id: uuid.UUID
    version: int
    change_summary: str
    changes: list[dict]
    created_by: uuid.UUID | None
    created_at: datetime


class GraphVersionCompareRead(BaseModel):
    knowledge_object_id: uuid.UUID
    from_version: int
    to_version: int
    changes: list[dict]
    relationship_status_transitions: list[dict]
