"""Append-only record of an approved soft merge between two Entity rows."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EntityMergeEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "entity_merge_events"
    __table_args__ = (
        CheckConstraint("source_entity_id <> target_entity_id", name="different_entities"),
        ForeignKeyConstraint(
            ["source_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_entity_merge_events_source_scope",
        ),
        ForeignKeyConstraint(
            ["target_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_entity_merge_events_target_scope",
        ),
        UniqueConstraint("source_entity_id", name="uq_entity_merge_events_source"),
        Index("ix_entity_merge_events_topic_created", "organization_id", "knowledge_object_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    source_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    target_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    source_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    target_before_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    target_after_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    impact_summary: Mapped[dict] = mapped_column(JSONB, nullable=False)
