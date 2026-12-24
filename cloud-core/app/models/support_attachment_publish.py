"""Durable coordination markers for transactional support-attachment files."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Integer, String, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, utcnow


class SupportAttachmentPublishOp(Base):
    """A transaction-scoped marker for one staged attachment publication.

    The row is inserted in the same database transaction as the attachment
    metadata.  It therefore exists after commit and disappears on rollback,
    giving recovery an authoritative database-side answer for every staged
    file.
    """

    __tablename__ = "support_attachment_publish_ops"
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending','conflict')",
            name="ck_support_attachment_publish_ops_state",
        ),
        CheckConstraint(
            "byte_size BETWEEN 1 AND 5242880",
            name="ck_support_attachment_publish_ops_size",
        ),
        Index(
            "ix_support_attachment_publish_ops_target",
            "organization_id",
            "attachment_id",
        ),
        Index(
            "ix_support_attachment_publish_ops_created",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, default=utcnow
    )