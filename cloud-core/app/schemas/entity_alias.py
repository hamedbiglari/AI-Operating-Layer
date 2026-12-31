"""Read contract for Entity alias provenance history."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class EntityAliasEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    knowledge_object_id: uuid.UUID
    entity_id: uuid.UUID
    alias_label: str
    normalized_key: str | None
    event_type: str
    origin: str
    source_entity_id: uuid.UUID | None
    merge_event_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
