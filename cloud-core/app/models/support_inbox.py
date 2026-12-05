"""Private support conversations between an account user and a platform administrator."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy import TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SupportThread(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_threads"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_support_threads_id_organization_id"),
        UniqueConstraint("owner_user_id", "request_id", name="uq_support_threads_owner_request"),
        ForeignKeyConstraint(
            ["owner_user_id", "organization_id"], ["users.id", "users.organization_id"],
            ondelete="CASCADE", name="fk_support_threads_owner_org",
        ),
        CheckConstraint("status IN ('open', 'closed')", name="status"),
        Index("ix_support_threads_owner_activity", "organization_id", "owner_user_id", "last_message_at"),
        Index("ix_support_threads_admin_activity", "status", "last_message_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="open")
    last_message_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    request_id: Mapped[str] = mapped_column(String(80), nullable=False)


class SupportMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["thread_id", "organization_id"], ["support_threads.id", "support_threads.organization_id"],
            ondelete="CASCADE", name="fk_support_messages_thread_org",
        ),
        UniqueConstraint("thread_id", "request_id", name="uq_support_messages_thread_request"),
        CheckConstraint("author_kind IN ('user', 'platform_admin')", name="author_kind"),
        CheckConstraint("char_length(body) BETWEEN 1 AND 10000", name="body_length"),
        Index("ix_support_messages_thread_created", "thread_id", "created_at", "id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    thread_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    )
    author_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    request_id: Mapped[str] = mapped_column(String(80), nullable=False)
