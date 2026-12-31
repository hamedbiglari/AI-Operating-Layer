"""Durable coordination markers for transactional original-source files."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Integer, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, utcnow


class OriginalSourcePublishOp(Base):
    __tablename__ = "original_source_publish_ops"
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending','conflict')",
            name="ck_original_source_publish_ops_state",
        ),
        CheckConstraint(
            "byte_size BETWEEN 1 AND 268435456",
            name="ck_original_source_publish_ops_size",
        ),
        Index(
            "ix_original_source_publish_ops_target",
            "organization_id",
            "owner_user_id",
            "source_hash",
        ),
        Index(
            "ix_original_source_publish_ops_created",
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
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    suffix: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, default=utcnow
    )