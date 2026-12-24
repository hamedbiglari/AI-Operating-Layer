"""Durable direct support tickets and message history."""
import uuid
from datetime import datetime
import sqlalchemy as sa
from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, TIMESTAMP, UniqueConstraint, text
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SupportTicket(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_support_tickets_id_org"),
        ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"],
                             ondelete="CASCADE", name="fk_support_tickets_owner_org"),
        CheckConstraint("status IN ('open','waiting_on_user','waiting_on_admin','closed')", name="ck_support_tickets_status"),
        CheckConstraint("priority IN ('low','normal','high','urgent')", name="ck_support_tickets_priority"),
        CheckConstraint("category IN ('account','billing','knowledge','technical','other')", name="ck_support_tickets_category"),
        CheckConstraint("language IN ('en','fa')", name="ck_support_tickets_language"),
        CheckConstraint(
            "channel_provider IS NULL OR channel_provider IN ('telegram','whatsapp')",
            name="ck_support_tickets_channel_provider",
        ),
        Index("ix_support_tickets_queue", "status", "priority", "last_message_at"),
        Index("ix_support_tickets_owner", "organization_id", "user_id", "last_message_at"),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False, default="other", server_default="other")
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal", server_default="normal")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open", server_default="open")
    language: Mapped[str] = mapped_column(String(2), nullable=False, default="en", server_default="en")
    last_message_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    channel_provider: Mapped[str | None] = mapped_column(String(24))
    channel_link_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("support_channel_links.id", ondelete="SET NULL", name="fk_support_tickets_channel_link"),
        nullable=True, index=True,
    )


class SupportTicketMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "support_ticket_messages"
    __table_args__ = (
        ForeignKeyConstraint(["ticket_id", "organization_id"], ["support_tickets.id", "support_tickets.organization_id"],
                             ondelete="CASCADE", name="fk_support_ticket_messages_ticket_org"),
        CheckConstraint("author_kind IN ('user','platform_admin','assistant')", name="ck_support_ticket_messages_author_kind"),
        CheckConstraint(
            "source IN ('dashboard','email','telegram','whatsapp')",
            name="ck_support_ticket_messages_source",
        ),
        UniqueConstraint("provider", "external_message_id", name="uq_support_ticket_messages_external"),
        UniqueConstraint("id", "ticket_id", "organization_id", name="uq_support_ticket_messages_id_ticket_org"),
        UniqueConstraint("id", "organization_id", name="uq_support_ticket_messages_id_org"),
        Index("ix_support_ticket_messages_thread", "organization_id", "ticket_id", "created_at"),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    author_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="dashboard", server_default="dashboard")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str | None] = mapped_column(String(32))
    external_message_id: Mapped[str | None] = mapped_column(String(255))
    attachments: Mapped[list["SupportTicketAttachment"]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SupportTicketAttachment.created_at",
        foreign_keys=lambda: [SupportTicketAttachment.message_id, SupportTicketAttachment.ticket_id,
                              SupportTicketAttachment.organization_id],
    )


class SupportTicketAttachment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Private, ticket-scoped file bytes attached to one support message."""

    __tablename__ = "support_ticket_attachments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["ticket_id", "organization_id"],
            ["support_tickets.id", "support_tickets.organization_id"],
            ondelete="CASCADE",
            name="fk_support_ticket_attachments_ticket_org",
        ),
        ForeignKeyConstraint(
            ["message_id", "ticket_id", "organization_id"],
            ["support_ticket_messages.id", "support_ticket_messages.ticket_id", "support_ticket_messages.organization_id"],
            ondelete="CASCADE",
            name="fk_support_ticket_attachments_message_ticket_org",
        ),
        CheckConstraint(
            "byte_size BETWEEN 1 AND 5242880",
            name="ck_support_ticket_attachments_size",
        ),
        CheckConstraint(
            "(message_id IS NULL AND expires_at IS NOT NULL) OR (message_id IS NOT NULL AND expires_at IS NULL)",
            name="ck_support_ticket_attachments_pending_state",
        ),
        Index("ix_support_ticket_attachments_ticket", "organization_id", "ticket_id", "created_at"),
        Index("ix_support_ticket_attachments_message", "message_id", "created_at"),
        Index("ix_support_ticket_attachments_expiry", "expires_at", postgresql_where=text("message_id IS NULL")),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL", name="fk_support_ticket_attachments_uploader")
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False, default="application/octet-stream")
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    message: Mapped[SupportTicketMessage | None] = relationship(
        back_populates="attachments",
        foreign_keys=[message_id, ticket_id, organization_id],
    )


class SupportVacation(Base):
    """Singleton support configuration created by migrations 0094 and 0095."""

    __tablename__ = "support_vacation"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(nullable=False)
    answers: Mapped[list] = mapped_column(sa.JSON, nullable=False)
    policy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_routing_policies.id", ondelete="SET NULL"),
    )
    generation: Mapped[int] = mapped_column(nullable=False, server_default="0")
