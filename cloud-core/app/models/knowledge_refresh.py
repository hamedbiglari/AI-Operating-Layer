"""Durable, owner-private request to incorporate a source-list snapshot into knowledge."""
from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeRefresh(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_refreshes"
    __table_args__ = (
        ForeignKeyConstraint(["knowledge_object_id", "organization_id"],
                             ["knowledge_objects.id", "knowledge_objects.organization_id"],
                             ondelete="CASCADE", name="fk_knowledge_refreshes_topic_org"),
        UniqueConstraint("knowledge_object_id", "manifest_hash", name="uq_knowledge_refreshes_manifest"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    policy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_manifest: Mapped[list] = mapped_column(JSONB, nullable=False)
    new_document_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    extraction_job_keys: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="preparing", index=True)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    version_number: Mapped[int | None] = mapped_column(Integer)
