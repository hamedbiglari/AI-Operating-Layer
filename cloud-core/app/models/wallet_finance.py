"""Hosted-service style wallet funding, payout, renewal and notice records."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, Index, Integer, String, Text, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


FINANCE_REQUEST_TYPES = ("top_up", "withdrawal", "renewal")
FINANCE_REQUEST_STATES = ("pending", "completed", "rejected", "cancelled")


class WalletFinanceRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A customer request never moves money until a staff reconciliation succeeds."""
    __tablename__ = "wallet_finance_requests"
    __table_args__ = (
        CheckConstraint(f"request_type IN ({', '.join(repr(x) for x in FINANCE_REQUEST_TYPES)})", name="request_type"),
        CheckConstraint(f"status IN ({', '.join(repr(x) for x in FINANCE_REQUEST_STATES)})", name="status"),
        CheckConstraint("amount_cents > 0", name="positive_amount"),
        CheckConstraint("payment_amount_cents > 0", name="payment_amount_positive"),
        CheckConstraint("discount_cents >= 0 AND amount_cents = payment_amount_cents + discount_cents", name="coupon_amount_breakdown"),
        UniqueConstraint("organization_id", "idempotency_key", name="uq_wallet_finance_request_idempotency"),
        UniqueConstraint("organization_id", "public_reference", name="uq_wallet_finance_request_reference"),
        Index("ix_wallet_finance_request_queue", "organization_id", "status", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    wallet_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False, index=True)
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    request_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending", index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payment_amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    coupon_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("coupons.id", ondelete="SET NULL", name="fk_wallet_finance_requests_coupon"), nullable=True)
    coupon_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    public_reference: Mapped[str] = mapped_column(String(40), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("wallet_reservations.id", ondelete="SET NULL"), nullable=True)
    billing_period: Mapped[str | None] = mapped_column(String(7), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    external_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    customer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    processing_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class WalletNotification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Private, durable in-app finance notice; no email provider is assumed."""
    __tablename__ = "wallet_notifications"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key", name="uq_wallet_notification_idempotency"),
        Index("ix_wallet_notification_unread", "organization_id", "user_id", "read_at"),
        Index("ix_wallet_notification_email_pending", "email_sent_at", "email_last_attempt_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    finance_request_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("wallet_finance_requests.id", ondelete="SET NULL"), nullable=True, index=True)
    notification_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    email_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    email_last_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    email_sent_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    email_error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class WalletRenewalPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A monthly renewal schedule that generates an in-app payment request in advance."""
    __tablename__ = "wallet_renewal_plans"
    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="positive_amount"),
        CheckConstraint("renewal_day BETWEEN 1 AND 28", name="renewal_day"),
        CheckConstraint("notice_days BETWEEN 1 AND 30", name="notice_days"),
        UniqueConstraint("organization_id", "user_id", name="uq_wallet_renewal_plans_org_user"),
        Index("ix_wallet_renewal_due", "enabled", "next_due_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    renewal_day: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    notice_days: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default="5")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    next_due_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
