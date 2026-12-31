"""Append-only history of decisions made on KTP Entity match suggestions."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EntityResolutionReviewEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "entity_resolution_review_events"
    __table_args__ = (
        CheckConstraint(
            "from_decision IS NULL OR from_decision IN ('confirmed_match', 'rejected_match')",
            name="from_decision",
        ),
        CheckConstraint("to_decision IN ('confirmed_match', 'rejected_match')", name="to_decision"),
        ForeignKeyConstraint(
            ["decision_id", "organization_id"],
            ["entity_resolution_decisions.id", "entity_resolution_decisions.organization_id"],
            ondelete="CASCADE", name="fk_entity_resolution_review_events_decision_scope",
        ),
        Index("ix_entity_resolution_review_events_decision_created", "decision_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    decision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_decision: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_decision: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False)
