"""Scheduled platform coupons and auditable wallet top-up redemptions."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, String, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Coupon(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "coupons"
    __table_args__ = (
        UniqueConstraint("code", name="uq_coupons_code"),
        CheckConstraint("discount_type IN ('percent','fixed')", name="ck_coupons_discount_type"),
        CheckConstraint("(discount_type = 'percent' AND discount_value BETWEEN 1 AND 95) OR (discount_type = 'fixed' AND discount_value > 0)", name="ck_coupons_discount_value"),
        CheckConstraint("min_amount_cents >= 0", name="ck_coupons_minimum"),
        CheckConstraint("max_redemptions IS NULL OR max_redemptions > 0", name="ck_coupons_max_redemptions"),
        CheckConstraint("per_user_limit > 0", name="ck_coupons_per_user_limit"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_coupons_date_window"),
        Index("ix_coupons_active_window", "active", "starts_at", "ends_at"),
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True,
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    discount_type: Mapped[str] = mapped_column(String(12), nullable=False)
    # percent: integer whole percent (1..95); fixed: minor currency units (cents).
    discount_value: Mapped[int] = mapped_column(Integer, nullable=False)
    min_amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    starts_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    max_redemptions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    per_user_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)


class CouponRedemption(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "coupon_redemptions"
    __table_args__ = (
        UniqueConstraint("finance_request_id", name="uq_coupon_redemptions_request"),
        ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"],
                             ondelete="CASCADE", name="fk_coupon_redemptions_user_org"),
        CheckConstraint("status IN ('reserved','redeemed','released')", name="ck_coupon_redemptions_status"),
        CheckConstraint("amount_cents > 0 AND discount_cents > 0 AND discount_cents < amount_cents",
                        name="ck_coupon_redemptions_amounts"),
        Index("ix_coupon_redemptions_limit", "coupon_id", "status", "user_id"),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    coupon_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("coupons.id", ondelete="RESTRICT"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    finance_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("wallet_finance_requests.id", ondelete="CASCADE"), nullable=False)
    coupon_code: Mapped[str] = mapped_column(String(40), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="reserved", server_default="reserved")
    redeemed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
