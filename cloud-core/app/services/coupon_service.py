"""Coupon validation and reservation rules for wallet top-ups."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.coupon import Coupon, CouponRedemption


def normalize_code(value: str | None) -> str:
    return (value or "").strip().upper()


def current_coupon(
    db: Session, code: str | None, *, organization_id: UUID | None = None, lock: bool = False,
) -> Coupon:
    normalized = normalize_code(code)
    if not normalized:
        raise HTTPException(422, "Enter a discount code.")
    # Campaigns without a tenant context may only advertise platform coupons.
    scope = Coupon.organization_id.is_(None)
    if organization_id is not None:
        scope = or_(scope, Coupon.organization_id == organization_id)
    query = select(Coupon).where(Coupon.code == normalized, scope)
    row = db.scalar(query.with_for_update() if lock else query)
    now = datetime.now(timezone.utc)
    if row is None or not row.active or row.starts_at > now or (row.ends_at is not None and row.ends_at <= now):
        raise HTTPException(422, "This discount code is invalid, inactive, or outside its scheduled dates.")
    return row


def quote_coupon(
    db: Session, *, code: str | None, amount_cents: int, user_id: UUID,
    organization_id: UUID, lock: bool = False, check_limits: bool = True,
) -> dict:
    if amount_cents <= 0:
        raise HTTPException(422, "Top-up amount must be positive.")
    coupon = current_coupon(db, code, organization_id=organization_id, lock=lock)
    if amount_cents < coupon.min_amount_cents:
        raise HTTPException(422, "This code requires a higher top-up amount.")
    if check_limits:
        active_statuses = ("reserved", "redeemed")
        if coupon.max_redemptions is not None:
            total = db.scalar(select(func.count()).select_from(CouponRedemption).where(
                CouponRedemption.coupon_id == coupon.id, CouponRedemption.status.in_(active_statuses)
            )) or 0
            if total >= coupon.max_redemptions:
                raise HTTPException(409, "This discount code has reached its redemption limit.")
        used = db.scalar(select(func.count()).select_from(CouponRedemption).where(
            CouponRedemption.coupon_id == coupon.id, CouponRedemption.user_id == user_id,
            CouponRedemption.status.in_(active_statuses)
        )) or 0
        if used >= coupon.per_user_limit:
            raise HTTPException(409, "You have already used this discount code the allowed number of times.")
    discount = (
        amount_cents * coupon.discount_value // 100
        if coupon.discount_type == "percent"
        else min(coupon.discount_value, amount_cents - 1)
    )
    if discount <= 0 or discount >= amount_cents:
        raise HTTPException(422, "This code cannot be applied to that amount.")
    return {
        "coupon": coupon,
        "coupon_id": coupon.id,
        "coupon_code": coupon.code,
        "discount_cents": discount,
        "payment_amount_cents": amount_cents - discount,
        "amount_cents": amount_cents,
    }


def campaign_coupon_available(db: Session, code: str | None) -> bool:
    if not code:
        return False
    try:
        current_coupon(db, code, lock=False)
    except HTTPException:
        return False
    return True
