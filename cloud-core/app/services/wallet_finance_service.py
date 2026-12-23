"""Manual-confirmation finance workflows layered on the immutable wallet ledger.

External card/bank rails are deliberately not emulated. Customers can submit
funding or payout requests; an authorized account operator confirms a real
external reference before any credit or withdrawal is posted.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.billing_wallet import Payment, WalletLedgerEntry, WalletReservation
from app.models.wallet_finance import WalletFinanceRequest, WalletNotification, WalletRenewalPlan
from app.models.coupon import CouponRedemption
from app.services import coupon_service
from app.models.user import User
from app.services import billing_service as billing
from app.services.audit import record_audit_log


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _request_data(row: WalletFinanceRequest) -> dict[str, Any]:
    return {key: getattr(row, key) for key in (
        "id", "organization_id", "wallet_id", "requested_by_user_id", "request_type", "status",
        "amount_cents", "payment_amount_cents", "discount_cents", "coupon_id", "coupon_code", "currency", "public_reference", "billing_period", "due_at",
        "external_reference", "customer_note", "processed_by_user_id", "processed_at",
        "processing_note", "created_at", "closed_at",
    )}


def _notify(
    db: Session, *, organization_id: UUID, user_id: UUID, request_id: UUID | None,
    notification_type: str, title: str, body: str, idempotency_key: str,
) -> WalletNotification:
    existing = db.scalar(select(WalletNotification).where(
        WalletNotification.organization_id == organization_id,
        WalletNotification.idempotency_key == idempotency_key,
    ))
    if existing is not None:
        return existing
    row = WalletNotification(
        organization_id=organization_id, user_id=user_id, finance_request_id=request_id,
        notification_type=notification_type, title=title, body=body, idempotency_key=idempotency_key,
    )
    db.add(row)
    db.flush()
    return row


def create_finance_request(
    db: Session, *, organization_id: UUID, user_id: UUID, request_type: str,
    amount_cents: int, idempotency_key: str, customer_note: str | None = None,
    billing_period: str | None = None, due_at: datetime | None = None, coupon_code: str | None = None,
) -> dict:
    if request_type not in {"top_up", "withdrawal", "renewal"}:
        raise HTTPException(422, "Unsupported wallet request type.")
    amount = billing._amount(amount_cents)
    coupon_code = coupon_service.normalize_code(coupon_code) or None
    if coupon_code and request_type != "top_up":
        raise HTTPException(422, "Discount codes can only be used on wallet top-ups.")
    if len(idempotency_key) < 8 or len(idempotency_key) > 200:
        raise HTTPException(422, "Invalid idempotency key.")

    existing = db.scalar(select(WalletFinanceRequest).where(
        WalletFinanceRequest.organization_id == organization_id,
        WalletFinanceRequest.idempotency_key == idempotency_key,
    ))
    if existing is not None:
        if existing.requested_by_user_id != user_id:
            raise HTTPException(404, "Wallet request not found.")
        if existing.request_type != request_type or existing.amount_cents != amount or (existing.coupon_code or None) != coupon_code:
            raise HTTPException(409, "This request key was already used with different finance details.")
        return _request_data(existing)

    w = billing.wallet(db, organization_id, user_id, lock=True)
    # The wallet row lock serializes duplicate creation and concurrent holds.
    existing = db.scalar(select(WalletFinanceRequest).where(
        WalletFinanceRequest.organization_id == organization_id,
        WalletFinanceRequest.idempotency_key == idempotency_key,
    ))
    if existing is not None:
        if existing.requested_by_user_id != user_id:
            db.rollback()
            raise HTTPException(404, "Wallet request not found.")
        if existing.request_type != request_type or existing.amount_cents != amount or (existing.coupon_code or None) != coupon_code:
            db.rollback()
            raise HTTPException(409, "This request key was already used with different finance details.")
        db.rollback()
        return _request_data(existing)

    coupon_quote = None
    if coupon_code:
        coupon_quote = coupon_service.quote_coupon(
            db, code=coupon_code, amount_cents=amount, user_id=user_id,
            organization_id=organization_id, lock=True, check_limits=True,
        )
    request_id = uuid.uuid4()
    public_reference = "AF-" + uuid.uuid4().hex[:12].upper()
    reservation_id = None
    if request_type == "withdrawal":
        if billing.balances(db, w)["available_cents"] < amount:
            db.rollback()
            raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, "Insufficient available wallet balance for withdrawal.")
        reservation_id = uuid.uuid4()
        reservation = WalletReservation(
            id=reservation_id, organization_id=organization_id, wallet_id=w.id,
            amount_cents=amount, status="held",
            reference=f"Withdrawal request {public_reference}",
            idempotency_key=f"finance-withdrawal:{request_id}",
        )
        db.add(reservation)
        db.flush()
        billing._entry(
            db, w, "reservation", -amount, f"withdrawal-hold:{request_id}",
            reservation_id=reservation.id, reference=public_reference,
            note="held for a pending withdrawal request",
        )

    row = WalletFinanceRequest(
        id=request_id, organization_id=organization_id, wallet_id=w.id,
        requested_by_user_id=user_id, request_type=request_type, status="pending",
        amount_cents=amount,
        payment_amount_cents=(coupon_quote["payment_amount_cents"] if coupon_quote else amount),
        discount_cents=(coupon_quote["discount_cents"] if coupon_quote else 0),
        coupon_id=(coupon_quote["coupon_id"] if coupon_quote else None),
        coupon_code=(coupon_quote["coupon_code"] if coupon_quote else None),
        currency=w.currency, public_reference=public_reference,
        idempotency_key=idempotency_key, reservation_id=reservation_id,
        billing_period=billing_period, due_at=due_at, customer_note=(customer_note or "").strip()[:1000] or None,
    )
    db.add(row)
    if coupon_quote:
        # The redemption references the request by ID without an ORM relationship.
        # Insert its parent first, keeping both writes in the same transaction.
        try:
            db.flush([row])
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "The finance request conflicts with an existing request.") from exc
        db.add(CouponRedemption(
            organization_id=organization_id, coupon_id=coupon_quote["coupon_id"],
            user_id=user_id, finance_request_id=row.id, coupon_code=coupon_quote["coupon_code"],
            amount_cents=amount, discount_cents=coupon_quote["discount_cents"], status="reserved",
        ))
    _notify(
        db, organization_id=organization_id, user_id=user_id, request_id=row.id,
        notification_type="wallet_renewal_due" if request_type == "renewal" else "wallet_request_received",
        title="Monthly wallet credit renewal due" if request_type == "renewal" else "Wallet request received",
        body=(
            f"Your monthly wallet-credit renewal of {amount / 100:.2f} {w.currency} for {billing_period} "
            f"is due {due_at.strftime('%Y-%m-%d') if due_at else 'soon'}. Request {public_reference} "
            "is awaiting payment verification."
            if request_type == "renewal" else
            f"{request_type.replace('_', ' ').title()} request {public_reference} is awaiting review."
        ),
        idempotency_key=f"request:{row.id}:received",
    )
    record_audit_log(
        db, organization_id=organization_id, user_id=user_id, action="wallet.finance_request.created",
        resource_type="wallet_finance_request", resource_id=row.id,
        new_value={"request_type": request_type, "amount_cents": amount, "currency": w.currency,
                   "public_reference": public_reference, "payment_amount_cents": row.payment_amount_cents,
                   "discount_cents": row.discount_cents, "coupon_code": row.coupon_code},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The finance request was already submitted or conflicts with another ledger event.") from exc
    db.refresh(row)
    return _request_data(row)


def list_finance_requests(
    db: Session, *, organization_id: UUID, user_id: UUID, include_organization: bool,
    limit: int, offset: int,
) -> dict:
    stmt = (
        select(WalletFinanceRequest, User.name, User.email)
        .outerjoin(User, User.id == WalletFinanceRequest.requested_by_user_id)
        .where(WalletFinanceRequest.organization_id == organization_id)
    )
    if not include_organization:
        stmt = stmt.where(WalletFinanceRequest.requested_by_user_id == user_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(WalletFinanceRequest.created_at.desc(), WalletFinanceRequest.id.desc())
        .limit(limit).offset(offset)
    ).all()
    items = []
    for request, name, email in rows:
        item = _request_data(request)
        item["requested_by_name"] = name
        item["requested_by_email"] = email
        items.append(item)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def list_notifications(db: Session, *, organization_id: UUID, user_id: UUID, limit: int, offset: int) -> dict:
    stmt = select(WalletNotification).where(
        WalletNotification.organization_id == organization_id, WalletNotification.user_id == user_id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(WalletNotification.created_at.desc(), WalletNotification.id.desc())
                      .limit(limit).offset(offset)).all()
    return {"items": [{
        "id": row.id, "notification_type": row.notification_type, "title": row.title, "body": row.body,
        "finance_request_id": row.finance_request_id, "read_at": row.read_at, "created_at": row.created_at,
        "email_sent_at": row.email_sent_at, "email_error": row.email_error, "email_attempts": row.email_attempts,
        "email_state": (
            "sent" if row.email_sent_at else
            "not_configured" if row.email_error == "SMTP is not configured" else
            "retrying" if row.email_error else "queued"
        ),
    } for row in rows], "total": total, "limit": limit, "offset": offset}


def mark_notification_read(db: Session, *, organization_id: UUID, user_id: UUID, notification_id: UUID) -> dict:
    row = db.scalar(select(WalletNotification).where(
        WalletNotification.id == notification_id,
        WalletNotification.organization_id == organization_id,
        WalletNotification.user_id == user_id,
    ).with_for_update())
    if row is None:
        raise HTTPException(404, "Wallet notification not found.")
    if row.read_at is None:
        row.read_at = _now()
        db.commit()
        db.refresh(row)
    return {"id": row.id, "read_at": row.read_at}


def _next_due(now: datetime, renewal_day: int) -> datetime:
    now = now.astimezone(timezone.utc)
    candidate = now.replace(day=renewal_day, hour=0, minute=0, second=0, microsecond=0)
    if candidate <= now:
        year, month = candidate.year, candidate.month + 1
        if month == 13:
            year, month = year + 1, 1
        candidate = candidate.replace(year=year, month=month, day=renewal_day)
    return candidate


def _next_due_after(current: datetime, renewal_day: int) -> datetime:
    current = current.astimezone(timezone.utc)
    year, month = current.year, current.month + 1
    if month == 13:
        year, month = year + 1, 1
    return current.replace(year=year, month=month, day=renewal_day)


def get_renewal_plan(db: Session, *, organization_id: UUID, user_id: UUID) -> dict:
    row = db.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == organization_id,
        WalletRenewalPlan.user_id == user_id,
    ))
    if row is None:
        w = billing.wallet(db, organization_id, user_id)
        return {"enabled": False, "amount_cents": None, "currency": w.currency,
                "renewal_day": 1, "notice_days": 5, "next_due_at": None}
    return {key: getattr(row, key) for key in (
        "id", "enabled", "amount_cents", "currency", "renewal_day", "notice_days", "next_due_at",
    )}


def save_renewal_plan(
    db: Session, *, organization_id: UUID, user_id: UUID, enabled: bool, amount_cents: int,
    renewal_day: int, notice_days: int,
) -> dict:
    if renewal_day < 1 or renewal_day > 28 or notice_days < 1 or notice_days > 30:
        raise HTTPException(422, "Renewal day must be 1–28 and reminder days 1–30.")
    amount = billing._amount(amount_cents)
    w = billing.wallet(db, organization_id, user_id, lock=True)
    row = db.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == organization_id,
        WalletRenewalPlan.user_id == user_id,
    ).with_for_update())
    due = _next_due(_now(), renewal_day)
    if row is None:
        row = WalletRenewalPlan(
            organization_id=organization_id, user_id=user_id, amount_cents=amount, currency=w.currency,
            renewal_day=renewal_day, notice_days=notice_days, enabled=enabled, next_due_at=due,
        )
        db.add(row)
    else:
        day_changed = row.renewal_day != renewal_day
        row.user_id, row.amount_cents, row.currency = user_id, amount, w.currency
        row.renewal_day, row.notice_days, row.enabled = renewal_day, notice_days, enabled
        if day_changed or row.next_due_at <= _now():
            row.next_due_at = _next_due(_now(), renewal_day)
    record_audit_log(
        db, organization_id=organization_id, user_id=user_id, action="wallet.renewal_plan.updated",
        resource_type="wallet_renewal_plan", resource_id=row.id,
        new_value={"enabled": enabled, "amount_cents": amount, "currency": w.currency,
                   "renewal_day": renewal_day, "notice_days": notice_days},
    )
    db.commit()
    db.refresh(row)
    return {key: getattr(row, key) for key in (
        "id", "enabled", "amount_cents", "currency", "renewal_day", "notice_days", "next_due_at",
    )}


def check_renewal_notice(db: Session, *, organization_id: UUID, user_id: UUID) -> dict:
    # Read due-state without locking so normal hourly checks do not contend on
    # wallet rows. A due plan is locked only after the wallet, matching
    # save_renewal_plan() and finance review's wallet -> plan lock order.
    observed = db.execute(select(
        WalletRenewalPlan.enabled,
        WalletRenewalPlan.next_due_at,
        WalletRenewalPlan.notice_days,
    ).where(
        WalletRenewalPlan.organization_id == organization_id,
        WalletRenewalPlan.user_id == user_id,
    )).one_or_none()
    if observed is None or not observed.enabled:
        return {"notice_due": False, "request": None, "plan": get_renewal_plan(db, organization_id=organization_id, user_id=user_id)}
    now = _now()
    if now < observed.next_due_at - timedelta(days=observed.notice_days):
        return {"notice_due": False, "request": None, "plan": get_renewal_plan(db, organization_id=organization_id, user_id=user_id)}

    billing.wallet(db, organization_id, user_id, lock=True)
    plan = db.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == organization_id,
        WalletRenewalPlan.user_id == user_id,
    ).with_for_update())
    if plan is None or not plan.enabled:
        return {"notice_due": False, "request": None, "plan": get_renewal_plan(db, organization_id=organization_id, user_id=user_id)}
    now = _now()
    if now < plan.next_due_at - timedelta(days=plan.notice_days):
        return {"notice_due": False, "request": None, "plan": get_renewal_plan(db, organization_id=organization_id, user_id=user_id)}
    period = plan.next_due_at.strftime("%Y-%m")
    key = f"renewal:{organization_id}:{user_id}:{period}"
    result = create_finance_request(
        db, organization_id=organization_id, user_id=user_id, request_type="renewal",
        amount_cents=plan.amount_cents, idempotency_key=key,
        customer_note=f"Monthly wallet-credit renewal for {period}.",
        billing_period=period, due_at=plan.next_due_at,
    )
    return {"notice_due": True, "request": result,
            "plan": get_renewal_plan(db, organization_id=organization_id, user_id=user_id)}


def _advance_renewal_period(
    db: Session, *, row: WalletFinanceRequest, actor_user_id: UUID, outcome: str,
) -> None:
    if row.request_type != "renewal" or not row.billing_period or not row.requested_by_user_id:
        return
    plan = db.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == row.organization_id,
        WalletRenewalPlan.user_id == row.requested_by_user_id,
    ).with_for_update())
    if plan is None or plan.next_due_at.strftime("%Y-%m") != row.billing_period:
        return
    previous_due = plan.next_due_at
    plan.next_due_at = _next_due_after(plan.next_due_at, plan.renewal_day)
    record_audit_log(
        db, organization_id=row.organization_id, user_id=actor_user_id,
        action="wallet.renewal_plan.period_advanced",
        resource_type="wallet_renewal_plan", resource_id=plan.id,
        old_value={"next_due_at": previous_due.isoformat(), "billing_period": row.billing_period},
        new_value={"next_due_at": plan.next_due_at.isoformat(), "outcome": outcome,
                   "finance_request_id": str(row.id)},
    )


def _settle_coupon_redemption(db: Session, row: WalletFinanceRequest, *, completed: bool) -> None:
    redemption = db.scalar(select(CouponRedemption).where(
        CouponRedemption.finance_request_id == row.id
    ).with_for_update())
    if redemption is not None and redemption.status == "reserved":
        redemption.status = "redeemed" if completed else "released"
        redemption.redeemed_at = _now() if completed else None


def _request_wallet(db: Session, row: WalletFinanceRequest) -> billing.Wallet:
    if row.requested_by_user_id is None:
        raise HTTPException(409, "The request wallet is no longer available.")
    wallet = db.scalar(select(billing.Wallet).where(
        billing.Wallet.id == row.wallet_id,
        billing.Wallet.organization_id == row.organization_id,
        billing.Wallet.owner_user_id == row.requested_by_user_id,
        billing.Wallet.currency == row.currency,
    ).with_for_update())
    if wallet is None:
        raise HTTPException(409, "The request wallet is no longer available.")
    return wallet


def _withdrawal_hold(db: Session, row: WalletFinanceRequest) -> WalletReservation:
    hold = db.scalar(select(WalletReservation).where(
        WalletReservation.id == row.reservation_id,
        WalletReservation.organization_id == row.organization_id,
        WalletReservation.wallet_id == row.wallet_id,
        WalletReservation.amount_cents == row.amount_cents,
        WalletReservation.idempotency_key == f"finance-withdrawal:{row.id}",
        WalletReservation.status == "held",
    ).with_for_update())
    if hold is None:
        raise HTTPException(409, "The withdrawal hold is no longer active.")
    return hold


def cancel_finance_request(
    db: Session, *, organization_id: UUID, user_id: UUID, request_id: UUID, can_manage_all: bool,
) -> dict:
    row = db.scalar(select(WalletFinanceRequest).where(
        WalletFinanceRequest.id == request_id, WalletFinanceRequest.organization_id == organization_id,
    ).with_for_update())
    if row is None or (row.requested_by_user_id != user_id and not can_manage_all):
        raise HTTPException(404, "Wallet request not found.")
    if row.status != "pending":
        raise HTTPException(409, f"Wallet request is already {row.status}.")
    if row.request_type == "withdrawal":
        wallet_row = _request_wallet(db, row)
        reservation = _withdrawal_hold(db, row)
        billing._entry(db, wallet_row, "release", reservation.amount_cents,
                       f"withdrawal-release:{row.id}", reservation_id=reservation.id,
                       reference=row.public_reference, note="withdrawal request cancelled")
        reservation.status, reservation.closed_at = "released", _now()
    _settle_coupon_redemption(db, row, completed=False)
    _advance_renewal_period(db, row=row, actor_user_id=user_id, outcome="cancelled")
    row.status, row.closed_at, row.processed_at = "cancelled", _now(), _now()
    _notify(db, organization_id=organization_id, user_id=row.requested_by_user_id or user_id,
            request_id=row.id, notification_type="wallet_request_cancelled",
            title="Wallet request cancelled", body=f"Request {row.public_reference} was cancelled.",
            idempotency_key=f"request:{row.id}:cancelled")
    record_audit_log(
        db, organization_id=organization_id, user_id=user_id, action="wallet.finance_request.cancelled",
        resource_type="wallet_finance_request", resource_id=row.id,
        new_value={"public_reference": row.public_reference, "request_type": row.request_type},
    )
    db.commit()
    db.refresh(row)
    return _request_data(row)


def review_finance_request(
    db: Session, *, organization_id: UUID, actor_user_id: UUID, request_id: UUID,
    action: str, external_reference: str | None, note: str | None,
) -> dict:
    if action not in {"complete", "reject"}:
        raise HTTPException(422, "Action must be complete or reject.")
    row = db.scalar(select(WalletFinanceRequest).where(
        WalletFinanceRequest.id == request_id, WalletFinanceRequest.organization_id == organization_id,
    ).with_for_update())
    if row is None:
        raise HTTPException(404, "Wallet request not found.")
    if row.status != "pending":
        raise HTTPException(409, f"Wallet request is already {row.status}.")
    external_reference = (external_reference or "").strip()
    if action == "complete" and not external_reference:
        raise HTTPException(422, "Enter the verified bank or payout reference before completing the request.")
    if len(external_reference) > 200:
        raise HTTPException(422, "External reference is too long.")
    w = _request_wallet(db, row)

    if row.request_type == "withdrawal" and action == "complete":
        # Reviewers hold the same wallet lock even when processing different requests.
        recorded = db.scalar(select(WalletFinanceRequest.id).where(
            WalletFinanceRequest.organization_id == organization_id,
            WalletFinanceRequest.wallet_id == w.id,
            WalletFinanceRequest.request_type == "withdrawal",
            WalletFinanceRequest.status == "completed",
            WalletFinanceRequest.external_reference == external_reference,
        ).limit(1))
        if recorded is not None:
            raise HTTPException(409, "This payout reference was already recorded for this wallet.")

    if row.request_type in {"top_up", "renewal"} and action == "complete":
        payment_key = f"manual-finance:{row.id}"
        payment = Payment(
            organization_id=organization_id, wallet_id=w.id, provider="manual",
            provider_payment_id=f"manual:{organization_id}:{external_reference}",
            amount_cents=row.payment_amount_cents, currency=row.currency, status="succeeded",
            idempotency_key=payment_key,
        )
        db.add(payment)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "That external payment reference has already been reconciled.") from exc
        billing._entry(
            db, w, "payment_captured", row.payment_amount_cents, f"finance-payment:{row.id}",
            payment_id=payment.id, reference=external_reference,
            note=f"manually verified external payment for {row.public_reference}",
        )
        if row.discount_cents:
            billing._entry(
                db, w, "credit_granted", row.discount_cents, f"finance-coupon:{row.id}",
                payment_id=payment.id, reference=row.coupon_code,
                note=f"coupon discount {row.coupon_code} for {row.public_reference}",
            )
        row.payment_id = payment.id
        _advance_renewal_period(db, row=row, actor_user_id=actor_user_id, outcome="completed")
    elif row.request_type == "withdrawal":
        reservation = _withdrawal_hold(db, row)
        if action == "complete":
            billing._entry(
                db, w, "release", reservation.amount_cents, f"withdrawal-release:{row.id}",
                reservation_id=reservation.id, reference=row.public_reference,
                note="withdrawal hold closed before payout",
            )
            billing._entry(
                db, w, "withdrawal", -row.amount_cents, f"withdrawal-paid:{row.id}",
                reservation_id=reservation.id, reference=external_reference,
                note=f"payout recorded for {row.public_reference}",
            )
            reservation.status, reservation.settled_cents, reservation.closed_at = "settled", row.amount_cents, _now()
        else:
            billing._entry(
                db, w, "release", reservation.amount_cents, f"withdrawal-release:{row.id}",
                reservation_id=reservation.id, reference=row.public_reference,
                note="withdrawal request rejected; hold released",
            )
            reservation.status, reservation.closed_at = "released", _now()
    if row.request_type == "renewal" and action == "reject":
        _advance_renewal_period(db, row=row, actor_user_id=actor_user_id, outcome="rejected")
    row.status = "completed" if action == "complete" else "rejected"
    if row.request_type == "top_up":
        _settle_coupon_redemption(db, row, completed=action == "complete")
    row.external_reference = external_reference or None
    row.processing_note = (note or "").strip()[:1000] or None
    row.processed_by_user_id, row.processed_at, row.closed_at = actor_user_id, _now(), _now()
    if row.requested_by_user_id is not None:
        _notify(
            db, organization_id=organization_id, user_id=row.requested_by_user_id, request_id=row.id,
            notification_type=f"wallet_request_{row.status}",
            title="Wallet request completed" if action == "complete" else "Wallet request rejected",
            body=(f"Request {row.public_reference} completed; the verified finance reference was recorded."
                  if action == "complete" else f"Request {row.public_reference} was rejected. {row.processing_note or ''}".strip()),
            idempotency_key=f"request:{row.id}:{row.status}",
        )
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="wallet.finance_request.completed" if action == "complete" else "wallet.finance_request.rejected",
        resource_type="wallet_finance_request", resource_id=row.id,
        old_value={"status": "pending", "request_type": row.request_type, "amount_cents": row.amount_cents,
                   "payment_amount_cents": row.payment_amount_cents, "discount_cents": row.discount_cents,
                   "coupon_code": row.coupon_code},
        new_value={"status": row.status, "external_reference": external_reference or None,
                   "processing_note": row.processing_note},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The bank reference or ledger event was already recorded.") from exc
    db.refresh(row)
    return _request_data(row)


def payment_instructions() -> dict:
    text = (settings.WALLET_MANUAL_PAYMENT_INSTRUCTIONS or "").strip()
    return {
        "available": bool(text),
        "instructions": text or None,
        "confirmation": "Credits are added only after an authorized operator verifies the external payment reference.",
    }
