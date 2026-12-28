"""
KnowledgeGap: tracks a specific, actionable deficiency in a Knowledge
Object (master spec section 20) - e.g. "no clinical evidence found yet
for this claim" or "missing an authoritative source for origin". These
are what the future Research Engine (Phase 5) consumes to decide what
to look for next; Phase 2 only implements the gap record itself and its
manual lifecycle (open -> in_progress -> resolved/dismissed).
"""

import uuid

from sqlalchemy import CheckConstraint, Enum as SAEnum, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import GapPriority, GapRecommendedAction, GapStatus, GapType


class KnowledgeGap(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_gaps"
    __table_args__ = (
        CheckConstraint("(privacy_state = 'private' AND owner_user_id IS NOT NULL) OR "
                        "(privacy_state IN ('shared', 'quarantined') AND owner_user_id IS NULL)",
                        name="ck_knowledge_gaps_privacy_owner"),
        Index("ix_knowledge_gaps_privacy_owner", "organization_id", "privacy_state", "owner_user_id"),
        ForeignKeyConstraint(
            ["source_evidence_conflict_id", "organization_id", "knowledge_object_id"],
            ["evidence_conflicts.id", "evidence_conflicts.organization_id", "evidence_conflicts.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_knowledge_gaps_source_conflict_scope",
        ),
        UniqueConstraint("source_evidence_conflict_id", name="uq_knowledge_gaps_source_conflict"),
    )
    privacy_state: Mapped[str] = mapped_column(String(20), nullable=False, default="shared", server_default="shared")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_objects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_evidence_conflict_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    gap_type: Mapped[GapType] = mapped_column(
        SAEnum(GapType, name="gap_type", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[GapPriority] = mapped_column(
        SAEnum(GapPriority, name="gap_priority", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=GapPriority.MEDIUM,
        server_default=GapPriority.MEDIUM.value,
    )
    status: Mapped[GapStatus] = mapped_column(
        SAEnum(GapStatus, name="gap_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=GapStatus.OPEN,
        server_default=GapStatus.OPEN.value,
    )
    recommended_action: Mapped[GapRecommendedAction | None] = mapped_column(
        SAEnum(GapRecommendedAction, name="gap_recommended_action", values_callable=lambda e: [m.value for m in e]),
        nullable=True,
    )

    # Section 23: a gap records why it exists, what evidence exists, what is missing,
    # the suggested resolution, and the full resolution history.
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    existing_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    missing_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggested_resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution_history: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)

    knowledge_object: Mapped["KnowledgeObject"] = relationship(back_populates="gaps")  # noqa: F821

    @property
    def knowledge_object_name(self) -> str:
        """The object's name for KnowledgeGapRead, so a list of gaps needs no
        call per row to name its objects (Rule 17). Lists load it with the
        gaps in one joined query."""
        return self.knowledge_object.canonical_name

    def __repr__(self) -> str:  # pragma: no cover
        return f"<KnowledgeGap id={self.id} type={self.gap_type.value} status={self.status.value}>"
