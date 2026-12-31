"""Platform-wide scheduled coupons and user-facing wallet discount quotes."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.coupon import Coupon, CouponRedemption
from app.models.billing_wallet import Wallet
from app.core.config import settings
from app.models.user import User
from app.security.dependencies import get_current_user, require_platform_admin
from app.services import coupon_service
from app.services.audit import record_audit_log

router = APIRouter(tags=["promotions"])
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,39}$")


class CouponCreate(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    name: str = Field(min_length=2, max_length=120)
    discount_type: str = Field(pattern="^(percent|fixed)$")
    discount_value: int = Field(gt=0)
    min_amount_cents: int = Field(default=0, ge=0)
    starts_at: datetime
    ends_at: datetime | None = None
    active: bool = True
    max_redemptions: int | None = Field(default=None, gt=0)
    per_user_limit: int = Field(default=1, ge=1, le=100)

    @model_validator(mode="after")
    def validate_coupon(self):
        self.code = self.code.strip().upper()
        if not _CODE.fullmatch(self.code):
            raise ValueError("Use 3–40 uppercase letters, digits, hyphens, or underscores.")
        if self.discount_type == "percent" and not 1 <= self.discount_value <= 95:
            raise ValueError("Percent discounts must be from 1 to 95 percent.")
        if self.starts_at.tzinfo is None or (self.ends_at and self.ends_at.tzinfo is None):
            raise ValueError("Schedule dates must include a timezone.")
        if self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("The end date must be after the start date.")
        return self

    model_config = {"extra": "forbid"}


class CouponPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    active: bool | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    max_redemptions: int | None = Field(default=None, gt=0)
    per_user_limit: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.starts_at and self.starts_at.tzinfo is None:
            raise ValueError("Schedule dates must include a timezone.")
        if self.ends_at and self.ends_at.tzinfo is None:
            raise ValueError("Schedule dates must include a timezone.")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("The end date must be after the start date.")
        if not self.model_fields_set:
            raise ValueError("At least one field is required.")
        return self

    model_config = {"extra": "forbid"}


class CouponQuote(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    amount_cents: int = Field(gt=0)

    model_config = {"extra": "forbid"}


def _out(row: Coupon) -> dict:
    return {**{name: getattr(row, name) for name in (
        "id", "code", "name", "discount_type", "discount_value", "min_amount_cents",
        "starts_at", "ends_at", "active", "max_redemptions", "per_user_limit", "created_at", "updated_at",
    )}, "currency": settings.WALLET_CURRENCY}


@router.get("/admin/billing/coupons")
def list_coupons(actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(Coupon).order_by(Coupon.created_at.desc(), Coupon.id.desc())).all()
    counts = dict(db.execute(
        select(CouponRedemption.coupon_id, func.count()).where(
            CouponRedemption.status.in_(("reserved", "redeemed"))
        ).group_by(CouponRedemption.coupon_id)
    ).all())
    items = []
    for row in rows:
        item = _out(row)
        item["redemptions_reserved_or_completed"] = counts.get(row.id, 0)
        items.append(item)
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="coupon.listed", resource_type="coupons", resource_id=None)
    db.commit()
    return {"items": items}


@router.post("/admin/billing/coupons", status_code=201)
def create_coupon(payload: CouponCreate, actor: User = Depends(require_platform_admin),
                  db: Session = Depends(get_db)):
    existing = db.scalar(select(Coupon.id).where(Coupon.code == payload.code))
    if existing is not None:
        raise HTTPException(409, "A discount code with this value already exists.")
    row = Coupon(**payload.model_dump(), created_by_user_id=actor.id)
    db.add(row)
    db.flush()
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="coupon.created", resource_type="coupon", resource_id=row.id,
        new_value={"code": row.code, "discount_type": row.discount_type,
                   "discount_value": row.discount_value, "starts_at": row.starts_at.isoformat(),
                   "ends_at": row.ends_at.isoformat() if row.ends_at else None})
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "A discount code with this value already exists.") from exc
    db.refresh(row)
    return _out(row)


@router.patch("/admin/billing/coupons/{coupon_id}")
def update_coupon(coupon_id: UUID, payload: CouponPatch,
                  actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    row = db.scalar(select(Coupon).where(Coupon.id == coupon_id).with_for_update())
    if row is None:
        raise HTTPException(404, "Discount code not found.")
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(row, key, value)
    if row.ends_at and row.ends_at <= row.starts_at:
        raise HTTPException(422, "The end date must be after the start date.")
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="coupon.updated", resource_type="coupon", resource_id=row.id,
        new_value={"active": row.active, "starts_at": row.starts_at.isoformat(),
                   "ends_at": row.ends_at.isoformat() if row.ends_at else None})
    db.commit()
    db.refresh(row)
    return _out(row)


@router.post("/billing/wallet/coupons/quote")
def quote_wallet_coupon(payload: CouponQuote, user: User = Depends(get_current_user),
                         db: Session = Depends(get_db)):
    quote = coupon_service.quote_coupon(
        db, code=payload.code, amount_cents=payload.amount_cents, user_id=user.id,
        organization_id=user.organization_id,
    )
    coupon = quote["coupon"]
    wallet = db.scalar(select(Wallet).where(
        Wallet.organization_id == user.organization_id, Wallet.owner_user_id == user.id,
    ))
    return {
        "code": coupon.code, "name": coupon.name, "discount_type": coupon.discount_type,
        "discount_value": coupon.discount_value, "amount_cents": quote["amount_cents"],
        "discount_cents": quote["discount_cents"],
        "payment_amount_cents": quote["payment_amount_cents"],
        "currency": wallet.currency if wallet is not None else settings.WALLET_CURRENCY,
        "starts_at": coupon.starts_at, "ends_at": coupon.ends_at,
    }
