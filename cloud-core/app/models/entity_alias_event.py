"""Append-only provenance for Entity alias additions, removals and inheritance."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EntityAliasEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "entity_alias_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('added', 'removed', 'inherited', 'legacy_observed')",
            name="event_type",
        ),
        CheckConstraint(
            "origin IN ('editor', 'entity_merge', 'legacy_unattributed')",
            name="origin",
        ),
        CheckConstraint(
            "(event_type = 'inherited' AND origin = 'entity_merge' AND source_entity_id IS NOT NULL AND merge_event_id IS NOT NULL) OR "
            "(event_type = 'legacy_observed' AND origin = 'legacy_unattributed') OR "
            "(event_type IN ('added', 'removed') AND origin = 'editor')",
            name="event_origin_matches",
        ),
        ForeignKeyConstraint(
            ["entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="CASCADE", name="fk_entity_alias_events_entity_scope",
        ),
        ForeignKeyConstraint(
            ["source_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_entity_alias_events_source_entity_scope",
        ),
        Index("ix_entity_alias_events_entity_created", "entity_id", "created_at", "id"),
        Index("ix_entity_alias_events_topic", "organization_id", "knowledge_object_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    alias_label: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    origin: Mapped[str] = mapped_column(String(30), nullable=False)
    source_entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    merge_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entity_merge_events.id", ondelete="RESTRICT"), nullable=True,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
