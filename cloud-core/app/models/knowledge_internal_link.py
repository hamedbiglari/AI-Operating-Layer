"""Semantic internal knowledge links (master prompt section 23).

An internal link connects one knowledge page to another knowledge page inside the
same tenant. It is deliberately a separate record from external scientific
citations: internal links never carry a citation number and citations never
create an internal link.
"""

import uuid

from sqlalchemy import (
    Boolean, CheckConstraint, Float, ForeignKey, Index, String, Text, TIMESTAMP,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

INTERNAL_LINK_STATUSES = ("suggested", "approved", "rejected")
INTERNAL_LINK_METHODS = ("canonical_name", "alias", "multilingual", "manual")


class KnowledgeInternalLink(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_internal_links"
    __table_args__ = (
        CheckConstraint(
            "status IN ('suggested', 'approved', 'rejected')",
            name="ck_knowledge_internal_links_status",
        ),
        CheckConstraint(
            "match_method IN ('canonical_name', 'alias', 'multilingual', 'manual')",
            name="ck_knowledge_internal_links_method",
        ),
        CheckConstraint(
            "status <> 'approved' OR target_knowledge_object_id IS NOT NULL",
            name="ck_knowledge_internal_links_approved_target",
        ),
        Index("ix_knowledge_internal_links_source", "organization_id", "source_knowledge_object_id"),
        Index("ix_knowledge_internal_links_target", "organization_id", "target_knowledge_object_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    source_knowledge_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_objects.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    target_knowledge_object_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_objects.id", ondelete="CASCADE"),
        nullable=True, index=True,
    )
    surface_term: Mapped[str] = mapped_column(String(300), nullable=False)
    matched_alias: Mapped[str | None] = mapped_column(String(300), nullable=True)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    match_method: Mapped[str] = mapped_column(String(30), nullable=False, default="canonical_name")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="suggested")
    proposed_new_page: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    proposed_page_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    )
    reviewed_at: Mapped[object | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"<KnowledgeInternalLink source={self.source_knowledge_object_id} "
            f"target={self.target_knowledge_object_id} status={self.status}>"
        )