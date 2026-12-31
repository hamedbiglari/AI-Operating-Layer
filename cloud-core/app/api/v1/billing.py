"""Wallet / payments API (ADR-104). Tenant-scoped; money-moving writes need OWNER or ADMIN."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.billing_wallet import LEDGER_TYPES, Payment, WalletLedgerEntry, WalletReservation
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import Page, PaginationParams, SortDirection, SortParams, apply_sort
from app.security.dependencies import get_current_user, require_roles
from app.services import billing_service as svc
from app.services import wallet_finance_service as finance_svc

router = APIRouter(prefix="/billing", tags=["billing"])
Admin = Depends(require_roles(UserRole.OWNER, UserRole.ADMIN))
Reader = Depends(get_current_user)


class ReserveIn(BaseModel):
    amount_cents: int = Field(gt=0)
    reference: str | None = Field(default=None, max_length=300)
    idempotency_key: str = Field(min_length=8, max_length=200)


class SettleIn(BaseModel):
    actual_cents: int = Field(ge=0)


class PaymentIn(BaseModel):
    amount_cents: int = Field(gt=0)
    idempotency_key: str = Field(min_length=8, max_length=200)

class FinanceRequestIn(BaseModel):
    amount_cents: int = Field(gt=0)
    idempotency_key: str = Field(min_length=8, max_length=200)
    customer_note: str | None = Field(default=None, max_length=1000)
    coupon_code: str | None = Field(default=None, min_length=3, max_length=40)

    model_config = {"extra": "forbid"}


class RenewalPlanIn(BaseModel):
    enabled: bool
    amount_cents: int = Field(gt=0)
    renewal_day: int = Field(ge=1, le=28)
    notice_days: int = Field(default=5, ge=1, le=30)

    model_config = {"extra": "forbid"}


class FinanceReviewIn(BaseModel):
    action: Literal["complete", "reject"]
    external_reference: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)

    model_config = {"extra": "forbid"}



class LedgerExportEntry(BaseModel):
    id: UUID
    entry_type: str = Field(max_length=30)
    amount_cents: int
    reservation_id: UUID | None
    payment_id: UUID | None
    reference: str | None = Field(max_length=300)
    note: str | None
    created_at: datetime


class LedgerExportPage(BaseModel):
    schema_version: Literal[1]
    organization_id: UUID
    limit: int = Field(gt=0)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)
    entries: list[LedgerExportEntry] = Field(max_length=200)


def _res(r: WalletReservation) -> dict:
    return {k: getattr(r, k) for k in ("id", "amount_cents", "settled_cents", "status", "reference", "created_at", "closed_at")}


def _pay(p: Payment) -> dict:
    return {k: getattr(p, k) for k in ("id", "provider", "amount_cents", "currency", "status", "failure_reason", "created_at", "updated_at")}


@router.get("/wallet")
def get_wallet(user: User = Reader, db: Session = Depends(get_db)) -> dict:
    w = svc.wallet(db, user.organization_id, user.id)
    db.commit()
    return {
        **svc.balances(db, w),
        "payment_provider": svc.provider_status(),
        "manual_payment": finance_svc.payment_instructions(),
    }


def _page(db, stmt, model, p, sort, default):  # noqa: ANN001, ANN202
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    stmt = apply_sort(stmt, model, sort, default_field=default, default_dir=SortDirection.DESC)
    return total, db.execute(stmt.limit(p.limit).offset(p.offset)).scalars().all()


@router.get("/usage")
def usage(user: User = Reader, db: Session = Depends(get_db)) -> dict:
    """Credit, AI-account quotas, the visibility budget and this month's tokens, each measured against the
    limit that enforces it (ADR-127). Charges are monthly and holds are current for the caller.
    Money amounts on AI accounts are shown to owners and admins only."""
    from app.models.user_preferences import UserPreferences

    pref = db.execute(select(UserPreferences).where(UserPreferences.organization_id == user.organization_id,
                                                    UserPreferences.user_id == user.id)).scalar_one_or_none()
    threshold = ((pref.usage_alert_threshold if pref else None) or 80) / 100
    out = svc.usage_summary(db, user.organization_id, user_id=user.id,
                            show_costs=user.role in (UserRole.OWNER, UserRole.ADMIN),
                            threshold=threshold)
    db.commit()            # the wallet row may have just been created
    return out


@router.get("/wallet/ledger", response_model=Page[dict])
def ledger(
    p: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    entry_type: str | None = None,
    user: User = Reader,
    db: Session = Depends(get_db),
) -> Page[dict]:
    if entry_type is not None and entry_type not in LEDGER_TYPES:
        raise HTTPException(422, "Unsupported wallet-ledger entry type.")

    ledger_model = WalletLedgerEntry
    wallet_row = svc.wallet(db, user.organization_id, user.id)
    db.commit()
    organization_filter = ledger_model.wallet_id == wallet_row.id
    # Both window totals run in this statement, so a concurrent ledger write
    # cannot mix two different balance snapshots.
    # Compute each entry's post-movement balance from all newer rows before
    # applying the display filter and pagination. The window runs in a
    # subquery so later-page balances remain exact.
    ranked = select(
        ledger_model.id.label("id"),
        func.coalesce(func.sum(ledger_model.amount_cents).over(), 0).label("current_available_cents"),
        func.coalesce(
            func.sum(ledger_model.amount_cents).over(
                order_by=(ledger_model.created_at.desc(), ledger_model.id.desc()),
                rows=(None, -1),
            ),
            0,
        ).label("newer_amount_cents"),
    ).where(organization_filter).subquery()
    stmt = (
        select(ledger_model, ranked.c.newer_amount_cents, ranked.c.current_available_cents)
        .join(ranked, ranked.c.id == ledger_model.id)
        .where(organization_filter)
    )
    if entry_type is not None:
        stmt = stmt.where(ledger_model.entry_type == entry_type)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    stmt = apply_sort(stmt, ledger_model, sort, default_field="created_at", default_dir=SortDirection.DESC)
    stmt = stmt.order_by(ledger_model.id.desc())
    page_rows = db.execute(stmt.limit(p.limit).offset(p.offset)).all()

    fields = ("id", "entry_type", "amount_cents", "reservation_id", "payment_id", "reference", "created_at")
    items = []
    for entry, newer_amount, current_available in page_rows:
        item = {key: getattr(entry, key) for key in fields}
        item["balance_after_cents"] = int(current_available or 0) - int(newer_amount or 0)
        items.append(item)
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/wallet/ledger/export.json")
def export_ledger(
    p: PaginationParams = Depends(),
    entry_type: str | None = None,
    user: User = Admin,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Download one selected page of the organization's append-only ledger."""
    ledger = WalletLedgerEntry
    if entry_type is not None and entry_type not in LEDGER_TYPES:
        raise HTTPException(422, "Unsupported wallet-ledger entry type.")
    stmt = select(ledger).where(ledger.organization_id == user.organization_id)
    if entry_type is not None:
        stmt = stmt.where(ledger.entry_type == entry_type)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(ledger.created_at, ledger.id).limit(p.limit).offset(p.offset))
    fields = ("id", "entry_type", "amount_cents", "reservation_id", "payment_id",
              "reference", "note", "created_at")
    return JSONResponse(jsonable_encoder({
        "schema_version": 1, "organization_id": user.organization_id,
        "limit": p.limit, "offset": p.offset, "total": total,
        "entries": [{field: getattr(row, field) for field in fields} for row in rows],
    }), headers={
        "Content-Disposition": f'attachment; filename="wallet-ledger-{p.offset}.json"',
        "Cache-Control": "no-store",
    })


@router.post("/wallet/ledger/export/preview", response_model=LedgerExportPage)
def preview_ledger_export(body: LedgerExportPage, user: User = Admin) -> JSONResponse:
    """Validate a saved ledger page for review without writing any records."""
    if body.organization_id != user.organization_id:
        raise HTTPException(status_code=403, detail="Export belongs to another organization")
    return JSONResponse(body.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@router.get("/wallet/reservations", response_model=Page[dict])
def reservations(p: PaginationParams = Depends(), sort: SortParams = Depends(), user: User = Reader, db: Session = Depends(get_db)):
    stmt = select(WalletReservation).where(WalletReservation.organization_id == user.organization_id)
    if user.role not in (UserRole.OWNER, UserRole.ADMIN):
        wallet_row = svc.wallet(db, user.organization_id, user.id)
        db.commit()
        stmt = stmt.where(WalletReservation.wallet_id == wallet_row.id)
    total, rows = _page(db, stmt, WalletReservation, p, sort, "created_at")
    return Page(items=[_res(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


@router.post("/wallet/top-up-requests", status_code=201)
def create_top_up_request(body: FinanceRequestIn, user: User = Reader, db: Session = Depends(get_db)) -> dict:
    """Create a pending manual top-up request. Credit is posted only after staff verifies payment."""
    return finance_svc.create_finance_request(
        db, organization_id=user.organization_id, user_id=user.id, request_type="top_up",
        amount_cents=body.amount_cents, idempotency_key=body.idempotency_key,
        customer_note=body.customer_note, coupon_code=body.coupon_code,
    )


@router.post("/wallet/withdrawal-requests", status_code=201)
def create_withdrawal_request(body: FinanceRequestIn, user: User = Reader, db: Session = Depends(get_db)) -> dict:
    """Hold the requested funds atomically until the organization operator completes or rejects payout."""
    return finance_svc.create_finance_request(
        db, organization_id=user.organization_id, user_id=user.id, request_type="withdrawal",
        amount_cents=body.amount_cents, idempotency_key=body.idempotency_key,
        customer_note=body.customer_note, coupon_code=body.coupon_code,
    )


@router.get("/wallet/finance-requests")
def finance_requests(
    p: PaginationParams = Depends(),
    include_organization: bool = False,
    user: User = Reader,
    db: Session = Depends(get_db),
) -> dict:
    can_manage = user.role in (UserRole.OWNER, UserRole.ADMIN)
    if include_organization and not can_manage:
        raise HTTPException(403, "Only account owners and admins can review organization finance requests.")
    return finance_svc.list_finance_requests(
        db, organization_id=user.organization_id, user_id=user.id,
        include_organization=include_organization and can_manage, limit=p.limit, offset=p.offset,
    )


@router.post("/wallet/finance-requests/{request_id}/cancel")
def cancel_finance_request(request_id: UUID, user: User = Reader, db: Session = Depends(get_db)) -> dict:
    return finance_svc.cancel_finance_request(
        db, organization_id=user.organization_id, user_id=user.id, request_id=request_id,
        can_manage_all=user.role in (UserRole.OWNER, UserRole.ADMIN),
    )


@router.post("/wallet/finance-requests/{request_id}/review")
def review_finance_request(
    request_id: UUID, body: FinanceReviewIn, user: User = Admin, db: Session = Depends(get_db),
) -> dict:
    return finance_svc.review_finance_request(
        db, organization_id=user.organization_id, actor_user_id=user.id, request_id=request_id,
        action=body.action, external_reference=body.external_reference, note=body.note,
    )


@router.get("/wallet/renewal")
def renewal_plan(user: User = Reader, db: Session = Depends(get_db)) -> dict:
    return finance_svc.get_renewal_plan(db, organization_id=user.organization_id, user_id=user.id)


@router.put("/wallet/renewal")
def update_renewal_plan(body: RenewalPlanIn, user: User = Reader, db: Session = Depends(get_db)) -> dict:
    return finance_svc.save_renewal_plan(
        db, organization_id=user.organization_id, user_id=user.id, enabled=body.enabled,
        amount_cents=body.amount_cents, renewal_day=body.renewal_day, notice_days=body.notice_days,
    )


@router.post("/wallet/renewal/check")
def check_wallet_renewal(user: User = Reader, db: Session = Depends(get_db)) -> dict:
    """Idempotently create the monthly renewal request once its reminder window opens."""
    return finance_svc.check_renewal_notice(db, organization_id=user.organization_id, user_id=user.id)


@router.get("/wallet/notifications")
def wallet_notifications(
    p: PaginationParams = Depends(), user: User = Reader, db: Session = Depends(get_db),
) -> dict:
    return finance_svc.list_notifications(
        db, organization_id=user.organization_id, user_id=user.id, limit=p.limit, offset=p.offset,
    )


@router.post("/wallet/notifications/{notification_id}/read")
def mark_wallet_notification_read(
    notification_id: UUID, user: User = Reader, db: Session = Depends(get_db),
) -> dict:
    return finance_svc.mark_notification_read(
        db, organization_id=user.organization_id, user_id=user.id, notification_id=notification_id,
    )


@router.post("/wallet/reservations", status_code=201)
def reserve(body: ReserveIn, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    return _res(svc.reserve(db, organization_id=user.organization_id, user_id=user.id,
                            amount_cents=body.amount_cents, reference=body.reference,
                            idempotency_key=body.idempotency_key))


@router.post("/wallet/reservations/{reservation_id}/settle")
def settle(reservation_id: UUID, body: SettleIn, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    return _res(svc.settle(db, organization_id=user.organization_id, user_id=user.id,
                           reservation_id=reservation_id, actual_cents=body.actual_cents))


@router.post("/wallet/reservations/{reservation_id}/release")
def release(reservation_id: UUID, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    return _res(svc.release(db, organization_id=user.organization_id, user_id=user.id,
                             reservation_id=reservation_id))


@router.get("/payments", response_model=Page[dict])
def payments(p: PaginationParams = Depends(), sort: SortParams = Depends(), user: User = Reader, db: Session = Depends(get_db)):
    stmt = select(Payment).where(Payment.organization_id == user.organization_id)
    if user.role not in (UserRole.OWNER, UserRole.ADMIN):
        wallet_row = svc.wallet(db, user.organization_id, user.id)
        db.commit()
        stmt = stmt.where(Payment.wallet_id == wallet_row.id)
    total, rows = _page(db, stmt, Payment, p, sort, "created_at")
    return Page(items=[_pay(x) for x in rows], total=total, limit=p.limit, offset=p.offset)


@router.post("/payments", status_code=201)
def create_payment(body: PaymentIn, response: Response, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    pay, created = svc.create_payment(db, organization_id=user.organization_id, user_id=user.id,
                                      amount_cents=body.amount_cents,
                                      idempotency_key=body.idempotency_key)
    if not created:
        response.status_code = 200
    return {**_pay(pay), "idempotent_replay": not created}


@router.post("/payments/{payment_id}/sandbox-complete")
def sandbox_complete(payment_id: UUID, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    return svc.sandbox_complete(db, organization_id=user.organization_id, user_id=user.id, payment_id=payment_id)


@router.post("/webhooks/{provider}")
async def webhook(provider: str, request: Request, db: Session = Depends(get_db),
                  x_signature: str | None = Header(default=None, alias="X-Webhook-Signature"),
                  x_timestamp: str | None = Header(default=None, alias="X-Webhook-Timestamp")) -> dict:
    body = await request.body()
    if len(body) > 64 * 1024:
        from fastapi import HTTPException
        raise HTTPException(413, "Payload too large.")
    return svc.handle_webhook(db, provider=provider, body=body, signature=x_signature, timestamp=x_timestamp)
