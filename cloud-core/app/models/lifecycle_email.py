"""Localized lifecycle/support email campaigns and durable delivery outbox."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, JSON, String, Text, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EmailCampaign(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "email_campaigns"
    __table_args__ = (
        UniqueConstraint("campaign_key", name="uq_email_campaigns_key"),
        CheckConstraint("campaign_key IN ('welcome','profile_completion','inactive_90d','account_deletion_warning')", name="ck_email_campaign_key"),
        CheckConstraint("delay_minutes BETWEEN 0 AND 525600", name="ck_email_campaign_delay"),
        CheckConstraint("inactivity_days BETWEEN 0 AND 3650", name="ck_email_campaign_inactivity"),
        CheckConstraint("length(subject_en) BETWEEN 1 AND 300", name="ck_email_campaign_subject_en"),
        CheckConstraint("length(subject_fa) BETWEEN 1 AND 300", name="ck_email_campaign_subject_fa"),
    )
    # NULL denotes a platform-wide template; tenant overrides can be scoped explicitly.
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True,
    )
    campaign_key: Mapped[str] = mapped_column(String(40), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    delay_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    inactivity_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    subject_en: Mapped[str] = mapped_column(String(300), nullable=False)
    body_en: Mapped[str] = mapped_column(Text, nullable=False)
    subject_fa: Mapped[str] = mapped_column(String(300), nullable=False)
    body_fa: Mapped[str] = mapped_column(Text, nullable=False)
    coupon_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class EmailOutbox(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "email_outbox"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_email_outbox_idempotency"),
        CheckConstraint("kind IN ('transactional','marketing','support')", name="ck_email_outbox_kind"),
        CheckConstraint("status IN ('pending','sending','sent','failed','suppressed')", name="ck_email_outbox_status"),
        CheckConstraint("attempts >= 0", name="ck_email_outbox_attempts"),
        CheckConstraint("language IN ('en','fa')", name="ck_email_outbox_language"),
        Index("ix_email_outbox_due", "status", "scheduled_at", "next_attempt_at"),
        Index("ix_email_outbox_user", "organization_id", "user_id", "created_at"),
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    recipient: Mapped[str] = mapped_column(String(320), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    campaign_key: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    language: Mapped[str] = mapped_column(String(2), nullable=False, default="en", server_default="en")
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    text_body: Mapped[str] = mapped_column(Text, nullable=False)
    html_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    headers: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    triggered_login_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    scheduled_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False, index=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
