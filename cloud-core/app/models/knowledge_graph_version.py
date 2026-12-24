"""Append-only graph change batches for one Knowledge Object revision."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeGraphVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_graph_versions"
    __table_args__ = (
        CheckConstraint("version > 0", name="positive_version"),
        CheckConstraint("jsonb_typeof(changes) = 'array' AND jsonb_array_length(changes) > 0", name="nonempty_changes"),
        UniqueConstraint("knowledge_object_id", "version", name="uq_knowledge_graph_versions_object_version"),
        ForeignKeyConstraint(
            ["knowledge_object_id", "organization_id"],
            ["knowledge_objects.id", "knowledge_objects.organization_id"],
            ondelete="CASCADE", name="fk_knowledge_graph_versions_object_scope",
        ),
        Index("ix_knowledge_graph_versions_topic_created", "organization_id", "knowledge_object_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    change_summary: Mapped[str] = mapped_column(String(500), nullable=False)
    changes: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
    )
