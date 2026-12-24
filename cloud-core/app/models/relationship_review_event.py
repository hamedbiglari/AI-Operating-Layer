"""Append-only history for human relationship evidence/reconciliation decisions."""

import uuid

from sqlalchemy import Enum as SAEnum, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import RelationshipValidationStatus


class RelationshipReviewEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "relationship_review_events"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    relationship_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("relationships.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    from_status: Mapped[RelationshipValidationStatus] = mapped_column(
        SAEnum(
            RelationshipValidationStatus,
            name="relationship_validation_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    to_status: Mapped[RelationshipValidationStatus] = mapped_column(
        SAEnum(
            RelationshipValidationStatus,
            name="relationship_validation_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
