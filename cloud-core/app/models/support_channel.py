"""Persistent account links and delivery outbox for external support channels."""
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON,
    String, Text, TIMESTAMP, UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SupportChannelLink(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_channel_links"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_support_channel_links_id_org"),
        ForeignKeyConstraint(
            ["user_id", "organization_id"],
            ["users.id", "users.organization_id"],
            ondelete="CASCADE",
            name="fk_support_channel_links_owner_org",
        ),
        CheckConstraint("channel IN ('telegram','whatsapp')", name="ck_support_channel_links_channel"),
        Index(
            "uq_support_channel_links_active_external",
            "channel", "external_chat_id", unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index(
            "uq_support_channel_links_active_owner",
            "organization_id", "user_id", "channel", unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_support_channel_links_owner", "organization_id", "user_id", "channel"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    external_chat_id: Mapped[str] = mapped_column(String(200), nullable=False)
    external_user_id: Mapped[str | None] = mapped_column(String(200))
    display_name: Mapped[str | None] = mapped_column(String(120))
    linked_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    last_inbound_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    last_outbound_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class SupportChannelLinkToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_channel_link_tokens"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "organization_id"],
            ["users.id", "users.organization_id"],
            ondelete="CASCADE",
            name="fk_support_channel_link_tokens_owner_org",
        ),
        CheckConstraint("channel IN ('telegram','whatsapp')", name="ck_support_channel_link_tokens_channel"),
        UniqueConstraint("token_hash", name="uq_support_channel_link_tokens_hash"),
        Index("ix_support_channel_link_tokens_expiry", "channel", "expires_at", "consumed_at"),
        Index("ix_support_channel_link_tokens_owner", "organization_id", "user_id", "channel"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(24), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class SupportChannelOutbox(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_channel_outbox"
    __table_args__ = (
        CheckConstraint("provider IN ('telegram','whatsapp')", name="ck_support_channel_outbox_provider"),
        CheckConstraint("status IN ('pending','sending','sent','failed','blocked')", name="ck_support_channel_outbox_status"),
        CheckConstraint("attempts >= 0", name="ck_support_channel_outbox_attempts"),
        UniqueConstraint("message_id", name="uq_support_channel_outbox_message"),
        ForeignKeyConstraint(["message_id", "organization_id"],
                             ["support_ticket_messages.id", "support_ticket_messages.organization_id"],
                             ondelete="CASCADE", name="fk_support_channel_outbox_message_org"),
        ForeignKeyConstraint(["link_id", "organization_id"],
                             ["support_channel_links.id", "support_channel_links.organization_id"],
                             ondelete="CASCADE", name="fk_support_channel_outbox_link_org"),
        Index("ix_support_channel_outbox_due", "status", "next_attempt_at", "locked_until"),
        Index("ix_support_channel_outbox_link", "link_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_ticket_messages.id", ondelete="CASCADE"), nullable=False
    )
    link_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_channel_links.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    provider_message_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default=text("'[]'::json"))
    last_error: Mapped[str | None] = mapped_column(String(500))
