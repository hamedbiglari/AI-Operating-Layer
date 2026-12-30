"""Promotional budget authority and recipient balances are independent of payment wallets."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.enums import UserStatus
from app.models.platform_admin import PlatformAdmin
from app.models.promotional_credit import PromotionalBudget, PromotionalPosting
from app.models.user import User
from app.security.dependencies import get_current_user, require_platform_admin
from app.services.billing_service import MAX_AMOUNT_CENTS

router = APIRouter(tags=["promotional credits"])


class Transfer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    amount_cents: int = Field(strict=True, gt=0, le=MAX_AMOUNT_CENTS)
    reason: str = Field(min_length=8, max_length=1000)
    idempotency_key: str = Field(min_length=8, max_length=150)


class Grant(Transfer):
    organization_id: UUID
    user_id: UUID


def post(db: Session, actor: User, body: Transfer, *, kind: str):
    currency = settings.WALLET_CURRENCY
    permission = PlatformAdmin.can_fund_promotions if kind == "fund" else PlatformAdmin.can_grant_promotions
    authorized = db.scalar(select(PlatformAdmin.id).where(
        PlatformAdmin.user_id == actor.id, PlatformAdmin.organization_id == actor.organization_id,
        permission.is_(True)).with_for_update(read=True))
    if authorized is None:
        raise HTTPException(403, "Promotional budget permission required.")
    org = body.organization_id if isinstance(body, Grant) else None
    user = body.user_id if isinstance(body, Grant) else None

    db.execute(insert(PromotionalBudget).values(currency=currency).on_conflict_do_nothing())
    available = db.scalar(select(PromotionalBudget.available).where(
        PromotionalBudget.currency == currency).with_for_update())
    old = db.scalar(select(PromotionalPosting).where(PromotionalPosting.idempotency_key == body.idempotency_key))
    fields = dict(currency=currency, actor_id=actor.id, kind=kind, organization_id=org, user_id=user,
                  amount=body.amount_cents, reason=body.reason)
    if old:
        if any(getattr(old, key) != value for key, value in fields.items()):
            raise HTTPException(409, "Idempotency key already used for a different posting.")
        return {"posting_id": old.id, "idempotent_replay": True}

    if kind == "grant":
        target = db.scalar(select(User.id).where(User.id == user, User.organization_id == org,
                           User.status == UserStatus.ACTIVE, User.deleted_at.is_(None)).with_for_update(read=True))
        if target is None:
            raise HTTPException(404, "Active recipient not found in this organization.")
        if available < body.amount_cents:
            raise HTTPException(409, "Insufficient promotional budget.")
    row = PromotionalPosting(**fields, idempotency_key=body.idempotency_key)
    db.add(row)
    db.flush()
    receipt = {"posting_id": row.id, "idempotent_replay": False}
    db.commit()
    return receipt


@router.post("/admin/promotions/funding")
def fund_budget(body: Transfer, actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return post(db, actor, body, kind="fund")


@router.post("/admin/promotions/grants")
def grant_credit(body: Grant, actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return post(db, actor, body, kind="grant")


@router.get("/billing/promotional-balance")
def personal_balance(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    amount = db.scalar(select(func.coalesce(func.sum(PromotionalPosting.amount), 0)).where(
        PromotionalPosting.currency == settings.WALLET_CURRENCY, PromotionalPosting.kind == "grant",
        PromotionalPosting.user_id == user.id, PromotionalPosting.organization_id == user.organization_id))
    return {"currency": settings.WALLET_CURRENCY, "promotional_cents": int(amount), "withdrawable_cents": 0}


@router.get("/admin/promotions/reconciliation")
def reconcile(actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    budget, journal = PromotionalBudget, PromotionalPosting
    row = db.execute(select(
        budget.available,
        func.coalesce(func.sum(case((journal.kind == "fund", journal.amount), else_=0)), 0),
        func.coalesce(func.sum(case((journal.kind == "grant", journal.amount), else_=0)), 0),
    ).outerjoin(journal, journal.currency == budget.currency)
     .where(budget.currency == settings.WALLET_CURRENCY).group_by(budget.currency, budget.available)).one_or_none()
    available, funded, granted = map(int, row or (0, 0, 0))
    return {"currency": settings.WALLET_CURRENCY, "available_cents": available, "funded_cents": funded,
            "granted_cents": granted, "reconciled": available + granted == funded}


@router.get("/admin/promotions/postings/{posting_id}")
def read_posting(posting_id: UUID, actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    row = db.get(PromotionalPosting, posting_id)
    if row is None:
        raise HTTPException(404, "Promotional posting not found.")
    budget = {"account": "platform_promotional_wallet"}
    if row.kind == "fund":
        source, destination = {"account": "authorized_promotional_budget"}, budget
    else:
        source = budget
        destination = {"account": "recipient_promotional_wallet", "organization_id": row.organization_id,
                       "user_id": row.user_id}
    return {"posting_id": row.id, "actor_id": row.actor_id, "reason": row.reason, "created_at": row.created_at,
            "currency": row.currency, "entries": [{**source, "amount_cents": -row.amount},
                                                  {**destination, "amount_cents": row.amount}]}
