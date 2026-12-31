"""
Wallet / ledger / reservations / payments (ADR-104, following ADR-084/086).

  available = sum(ledger amounts)            (reservations move money out of `available`)
  reserved  = sum(amount of HELD reservations)
  consumed  = -sum(ai_usage_charge entries)
Every financial event is one immutable ledger row with a unique idempotency key, so a retried
request or a replayed webhook can never move money twice.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.billing_wallet import Payment, PaymentWebhookEvent, Wallet, WalletLedgerEntry, WalletReservation
from app.models.billing_wallet import SETTLEMENT_RELEASE_NOTE

MAX_AMOUNT_CENTS = 10_000_000   # 100 000.00 per operation


def _now() -> datetime:
    return datetime.now(timezone.utc)


def wallet(db: Session, organization_id: UUID, user_id: UUID, *, lock: bool = False) -> Wallet:
    """Get or create the authenticated user's wallet; legacy null-owner rows are never spendable here."""
    from app.models.user import User

    if db.scalar(select(User.id).where(User.id == user_id, User.organization_id == organization_id)) is None:
        raise HTTPException(404, "Wallet owner not found.")
    q = select(Wallet).where(
        Wallet.organization_id == organization_id, Wallet.owner_user_id == user_id,
    )
    w = db.execute(q.with_for_update() if lock else q).scalar_one_or_none()
    if w is None:
        try:
            with db.begin_nested():
                db.add(Wallet(
                    organization_id=organization_id, owner_user_id=user_id,
                    currency=settings.WALLET_CURRENCY,
                ))
                db.flush()
        except IntegrityError:
            w = db.execute(q.with_for_update() if lock else q).scalar_one_or_none()
            if w is None:
                raise
        else:
            w = db.execute(q.with_for_update() if lock else q).scalar_one()
    return w


def balances(db: Session, w: Wallet) -> dict:
    available = db.execute(select(func.coalesce(func.sum(WalletLedgerEntry.amount_cents), 0))
                           .where(WalletLedgerEntry.wallet_id == w.id)).scalar_one()
    reserved = db.execute(select(func.coalesce(func.sum(WalletReservation.amount_cents), 0))
                          .where(WalletReservation.wallet_id == w.id, WalletReservation.status == "held")).scalar_one()
    consumed = -db.execute(select(func.coalesce(func.sum(WalletLedgerEntry.amount_cents), 0))
                           .where(WalletLedgerEntry.wallet_id == w.id, WalletLedgerEntry.entry_type == "ai_usage_charge")).scalar_one()
    return {"currency": w.currency, "available_cents": int(available), "reserved_cents": int(reserved),
            "consumed_cents": int(consumed), "balance_cents": int(available) + int(reserved)}


def _entry(db: Session, w: Wallet, entry_type: str, amount: int, key: str, **kw) -> WalletLedgerEntry:
    e = WalletLedgerEntry(organization_id=w.organization_id, wallet_id=w.id, entry_type=entry_type, amount_cents=amount,
                          idempotency_key=key, **kw)
    db.add(e)
    return e


def _amount(v: int) -> int:
    if not isinstance(v, int) or v <= 0 or v > MAX_AMOUNT_CENTS:
        raise HTTPException(422, f"amount must be an integer number of cents between 1 and {MAX_AMOUNT_CENTS}.")
    return v


# ---------------------------------------------------------------- reservations
def reserve(db: Session, *, organization_id: UUID, user_id: UUID, amount_cents: int, reference: str | None, idempotency_key: str) -> WalletReservation:
    _amount(amount_cents)
    w = wallet(db, organization_id, user_id, lock=True)
    existing = db.execute(select(WalletReservation).where(WalletReservation.organization_id == organization_id,
                                                          WalletReservation.idempotency_key == idempotency_key)).scalar_one_or_none()
    if existing:
        if existing.wallet_id != w.id:
            db.rollback()
            raise HTTPException(404, "Reservation not found.")
        if existing.amount_cents != amount_cents:
            raise HTTPException(409, "This idempotency key was already used with a different amount.")
        db.rollback()
        return existing
    if balances(db, w)["available_cents"] < amount_cents:
        db.rollback()
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, "Insufficient wallet balance for this reservation.")
    r = WalletReservation(organization_id=organization_id, wallet_id=w.id, amount_cents=amount_cents, status="held",
                          reference=reference, idempotency_key=idempotency_key)
    db.add(r)
    db.flush()
    _entry(db, w, "reservation", -amount_cents, f"res:{r.id}", reservation_id=r.id, reference=reference)
    db.commit()
    db.refresh(r)
    return r


def _reservation(db: Session, organization_id: UUID, user_id: UUID, reservation_id: UUID) -> WalletReservation:
    w = wallet(db, organization_id, user_id, lock=True)
    r = db.execute(select(WalletReservation).where(WalletReservation.id == reservation_id,
                                                   WalletReservation.organization_id == organization_id,
                                                   WalletReservation.wallet_id == w.id).with_for_update()).scalar_one_or_none()
    if r is None:
        db.rollback()
        raise HTTPException(404, "Reservation not found.")
    return r


def settle(
    db: Session, *, organization_id: UUID, user_id: UUID, reservation_id: UUID, actual_cents: int, commit: bool = True
) -> WalletReservation | None:
    """Close a hold and charge reported usage.

    When called from AIExecution finalization, commit=False lets the
    execution and its ledger charge commit atomically. If reported usage is
    above the conservative hold, that execution is still finalized and the
    hold stays open for reconciliation rather than silently undercharging.
    """
    if not isinstance(actual_cents, int) or actual_cents < 0:
        raise HTTPException(422, "actual_cents must be a non-negative integer.")
    r = _reservation(db, organization_id, user_id, reservation_id)
    if r.status == "settled":
        if r.settled_cents != actual_cents:
            if commit:
                db.rollback()
            raise HTTPException(409, "Reservation already settled with a different amount.")
        if commit:
            db.rollback()
        return r
    if r.status != "held":
        if commit:
            db.rollback()
        raise HTTPException(409, f"Reservation is {r.status}; only a held reservation can be settled.")
    if actual_cents > r.amount_cents:
        if commit:
            db.rollback()
            raise HTTPException(422, "Actual cost exceeds the reserved amount.")
        return None
    w = db.get(Wallet, r.wallet_id)
    _entry(db, w, "release", r.amount_cents, f"rel:{r.id}", reservation_id=r.id,
           reference=r.reference, note=SETTLEMENT_RELEASE_NOTE)
    if actual_cents:
        _entry(db, w, "ai_usage_charge", -actual_cents, f"chg:{r.id}", reservation_id=r.id, reference=r.reference)
    r.status, r.settled_cents, r.closed_at = "settled", actual_cents, _now()
    db.flush()
    if commit:
        db.commit()
        db.refresh(r)
    return r

def release(db: Session, *, organization_id: UUID, user_id: UUID, reservation_id: UUID) -> WalletReservation:
    r = _reservation(db, organization_id, user_id, reservation_id)
    if r.status == "released":
        db.rollback()
        return r
    if r.status != "held":
        db.rollback()
        raise HTTPException(409, f"Reservation is {r.status}; only a held reservation can be released.")
    _entry(db, db.get(Wallet, r.wallet_id), "release", r.amount_cents, f"rel:{r.id}", reservation_id=r.id, reference=r.reference)
    r.status, r.closed_at = "released", _now()
    db.commit()
    db.refresh(r)
    return r


# ---------------------------------------------------------------- payments + webhooks
def provider_status() -> dict:
    p = settings.PAYMENT_PROVIDER
    if not p:
        return {"provider": None, "status": "BLOCKED_EXTERNAL_DEPENDENCY",
                "manual_requests_available": True,
                "detail": "No automated payment provider is configured. Manual top-up requests are available and are credited only after staff verification."}
    if p == "sandbox":
        return {"provider": "sandbox", "status": "SANDBOX", "detail": "Development sandbox — no real money moves."}
    return {"provider": p, "status": "BLOCKED_EXTERNAL_DEPENDENCY",
            "manual_requests_available": True,
            "detail": f"Payment provider '{p}' has no automated adapter in this build; staff-verified manual requests remain available."}


def create_payment(db: Session, *, organization_id: UUID, user_id: UUID, amount_cents: int, idempotency_key: str) -> tuple[Payment, bool]:
    _amount(amount_cents)
    if settings.PAYMENT_PROVIDER != "sandbox":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, provider_status()["detail"])
    w = wallet(db, organization_id, user_id)
    statement = insert(Payment).values(
        organization_id=organization_id, wallet_id=w.id, provider="sandbox", provider_payment_id=f"sbx_{uuid.uuid4().hex}",
        amount_cents=amount_cents, currency=w.currency, status="pending", idempotency_key=idempotency_key,
    ).on_conflict_do_nothing(constraint="uq_payment_idempotency").returning(Payment)
    pay = db.scalars(statement).one_or_none()
    if pay is None:
        existing = db.scalars(select(Payment).where(Payment.organization_id == organization_id,
                                                     Payment.idempotency_key == idempotency_key)).one()
        if existing.wallet_id != w.id:
            raise HTTPException(404, "Payment not found.")
        if existing.amount_cents != amount_cents:
            raise HTTPException(409, "This idempotency key was already used with a different amount.")
        return existing, False
    db.commit()
    db.refresh(pay)
    return pay, True


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def handle_webhook(db: Session, *, provider: str, body: bytes, signature: str | None, timestamp: str | None) -> dict:
    if provider != settings.PAYMENT_PROVIDER or settings.PAYMENT_WEBHOOK_SECRET is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Webhooks for this provider are not configured.")
    if not signature or not timestamp or not timestamp.isdigit():
        raise HTTPException(401, "Missing webhook signature.")
    if abs(time.time() - int(timestamp)) > settings.PAYMENT_WEBHOOK_TOLERANCE_SECONDS:
        raise HTTPException(400, "Webhook timestamp outside the accepted window (possible replay).")
    expected = sign(settings.PAYMENT_WEBHOOK_SECRET.get_secret_value(), timestamp, body)
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "Invalid webhook signature.")
    try:
        evt = json.loads(body)
        event_id, event_type = str(evt["id"]), str(evt["type"])
        data = evt.get("data") or {}
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Malformed webhook payload.") from None
    # A caller may have already read the payment before another transaction completed it.
    # sandbox_complete may have loaded a pending Payment before a competing
    # webhook committed. Refresh the ORM instance after acquiring the row lock.
    payment_query = select(Payment).where(
        Payment.provider == provider, Payment.provider_payment_id == str(data.get("provider_payment_id", "")),
    ).with_for_update().execution_options(populate_existing=True)
    pay = db.scalars(payment_query).one_or_none()
    event_insert = insert(PaymentWebhookEvent).values(
        organization_id=pay.organization_id if pay else None, provider=provider, event_id=event_id,
        event_type=event_type, payment_id=pay.id if pay else None, payload=evt,
    ).on_conflict_do_nothing(constraint="uq_webhook_event").returning(PaymentWebhookEvent.id)
    if db.scalar(event_insert) is None:
        return {"status": "duplicate_ignored", "event_id": event_id}
    outcome = "recorded"
    if pay is not None and event_type == "payment.succeeded" and pay.status == "pending":
        if int(data.get("amount_cents", -1)) != pay.amount_cents or data.get("currency") != pay.currency:
            pay.status, pay.failure_reason = "failed", "amount or currency mismatch in provider event"
            outcome = "rejected_mismatch"
        else:
            pay.status = "succeeded"
            wallet_row = db.scalars(
                select(Wallet).where(Wallet.id == pay.wallet_id).with_for_update(key_share=True)
            ).one()
            _entry(db, wallet_row, "payment_captured", pay.amount_cents, f"pay:{pay.id}", payment_id=pay.id,
                   reference=pay.provider_payment_id)
            outcome = "credited"
    elif pay is not None and event_type == "payment.failed" and pay.status == "pending":
        pay.status, pay.failure_reason = "failed", str(data.get("reason", "provider reported failure"))[:500]
        outcome = "failed"
    db.commit()
    return {"status": outcome, "event_id": event_id}


def sandbox_complete(db: Session, *, organization_id: UUID, user_id: UUID, payment_id: UUID) -> dict:
    """Development only: emits the provider's success event through the SAME signed webhook path."""
    if settings.is_production or settings.PAYMENT_PROVIDER != "sandbox" or settings.PAYMENT_WEBHOOK_SECRET is None:
        raise HTTPException(404, "Not available.")
    owner_wallet = wallet(db, organization_id, user_id)
    pay = db.execute(select(Payment).where(Payment.id == payment_id, Payment.organization_id == organization_id,
                                           Payment.wallet_id == owner_wallet.id)).scalar_one_or_none()
    if pay is None:
        raise HTTPException(404, "Payment not found.")
    body = json.dumps({"id": f"evt_{uuid.uuid4().hex}", "type": "payment.succeeded",
                       "data": {"provider_payment_id": pay.provider_payment_id, "amount_cents": pay.amount_cents, "currency": pay.currency}}).encode()
    ts = str(int(time.time()))
    return handle_webhook(db, provider="sandbox", body=body, signature=sign(settings.PAYMENT_WEBHOOK_SECRET.get_secret_value(), ts, body), timestamp=ts)


# ------------------------------------------------------------------------------------------- usage & quota
# What the account has used and has left, in one place (dashboard "Usage", ADR-127). Every figure is read from
# the record that ENFORCES it — the wallet ledger, the routing service's monthly spend per AI account, the
# visibility budget row — so the meter shows exactly the number the limit is checked against. A quota with no
# configured limit is reported as such, never as 0 % or as unlimited.
NUDGE_THRESHOLD = 0.8


def _next_month(now: datetime) -> datetime:
    return (now.replace(day=28) + timedelta(days=4)).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0)


def _quota(key: str, label: str, *, used, limit, unit: str, resets_at, at_limit: str, detail: str | None = None,
           threshold: float = NUDGE_THRESHOLD) -> dict:
    pct = None
    if used is not None and limit not in (None, 0):
        pct = round(min(float(used) / float(limit), 9.99), 4)
    return {"key": key, "label": label, "used": None if used is None else float(used),
            "limit": None if limit is None else float(limit), "unit": unit, "percent": pct,
            "state": ("not_configured" if limit is None else "disabled" if float(limit) == 0 else
                      "exceeded" if pct is not None and pct >= 1 else
                      "warning" if pct is not None and pct >= threshold else "ok"),
            "resets_at": resets_at.isoformat() if resets_at else None, "at_limit": at_limit, "detail": detail}


def usage_summary(db: Session, organization_id: UUID, *, user_id: UUID, show_costs: bool, threshold: float = NUDGE_THRESHOLD) -> dict:
    from app.models.ai_center import AIProviderAccount
    from app.models.ai_execution import AIExecution
    from app.models.visibility_budget import VisibilityBudget
    from app.services.ai_routing_service import _month_spend

    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    resets = _next_month(now)
    w = wallet(db, organization_id, user_id)
    bal = balances(db, w)
    # Net credit put into the wallet: payments, grants and manual adjustments, less refunds and reversals.
    # Reservation/release entries only move money between "available" and "on hold", so they are not credit.
    credited = db.execute(select(func.coalesce(func.sum(WalletLedgerEntry.amount_cents), 0)).where(
        WalletLedgerEntry.wallet_id == w.id, WalletLedgerEntry.entry_type.in_(
            ("payment_captured", "credit_granted", "manual_adjustment", "refund", "credit_reversed")))).scalar_one()
    quotas = [_quota("wallet", "Prepaid credit", threshold=threshold, used=(bal["consumed_cents"] + bal["reserved_cents"]) / 100,
                     limit=(int(credited) / 100) if credited > 0 else None, unit=w.currency, resets_at=None,
                     at_limit="Work that would need more than the available balance is refused (HTTP 402 Payment "
                              "Required) before anything is spent; nothing fails silently.",
                     detail=f"{bal['available_cents'] / 100:.2f} {w.currency} available, "
                            f"{bal['reserved_cents'] / 100:.2f} on hold for running work")]
    for a in db.execute(select(AIProviderAccount).where(AIProviderAccount.organization_id == organization_id)
                        .order_by(AIProviderAccount.label)).scalars():
        spent = _month_spend(db, a)
        reset = a.quota_reset_at if a.quota_reset_at and a.quota_reset_at > now else resets
        q = _quota(f"ai_account:{a.id}", f"AI account · {a.label}", threshold=threshold, used=spent,
                   limit=a.spend_limit, unit=a.spend_limit_currency or "USD", resets_at=reset,
                   at_limit="Routing stops choosing this account for the rest of the month and falls back to the "
                            "next one in the policy; if none is left the job stops with SPEND_LIMIT.",
                   detail=("provider reports " + ", ".join(x for x in (
                       f"{a.remaining_tokens:,} tokens left" if a.remaining_tokens is not None else None,
                       f"{a.remaining_requests:,} requests left" if a.remaining_requests is not None else None) if x))
                   if (a.remaining_tokens is not None or a.remaining_requests is not None) else None)
        if not show_costs:
            q["used"] = q["limit"] = None          # amounts are admin-only (as in AI Center); the share is not
        quotas.append(q)
    vb = db.execute(select(VisibilityBudget).where(VisibilityBudget.organization_id == organization_id,
                                                   VisibilityBudget.period_key == now.strftime("%Y-%m"))
                    ).scalar_one_or_none()
    quotas.append(_quota("visibility", "AI visibility tests", threshold=threshold, used=vb.period_spent if vb else None,
                         limit=vb.period_limit if vb else None, unit=vb.currency if vb else "USD", resets_at=resets,
                         at_limit="A test that would cross the monthly budget is not run; it is recorded as "
                                  "budget-blocked instead."))
    recorded = func.coalesce(AIExecution.actual_provider_cost, AIExecution.estimated_provider_cost)
    currency = func.upper(AIExecution.currency)
    groups = db.execute(select(
        currency, func.count(), func.count(AIExecution.input_tokens), func.sum(AIExecution.input_tokens),
        func.sum(AIExecution.output_tokens), func.count(AIExecution.estimated_provider_cost),
        func.sum(AIExecution.estimated_provider_cost), func.count(recorded), func.sum(recorded)
    ).where(AIExecution.organization_id == organization_id, AIExecution.user_id == user_id,
            AIExecution.started_at >= month_start).group_by(currency).order_by(currency)).all()
    n, n_tok, tin, tout, n_cost = (sum(row[i] or 0 for row in groups) for i in range(1, 6))
    estimates = [row[6] for row in groups if row[5]]
    # The legacy scalar is only meaningful for a single currency.
    cost = float(estimates[0]) if show_costs and len(estimates) == 1 else None
    charged = db.scalar(select(func.sum(WalletLedgerEntry.amount_cents)).where(
        WalletLedgerEntry.wallet_id == w.id, WalletLedgerEntry.entry_type == "ai_usage_charge",
        WalletLedgerEntry.created_at >= month_start))
    financials = {
        "period_start": month_start.isoformat(), "currency": w.currency,
        "provider_costs_by_currency": [{"currency": row[0], "amount": float(row[8])}
                                       for row in groups if row[7]] if show_costs else [],
        "requests_without_provider_cost": n - sum(row[7] for row in groups),
        "central_credit_charged_cents": -int(charged or 0),
        "central_credit_held_cents": bal["reserved_cents"],
        "payment_provider": provider_status(),
    }
    tokens = {"period_start": month_start.isoformat(), "resets_at": resets.isoformat(), "requests": n,
              "input_tokens": int(tin) if n_tok else None, "output_tokens": int(tout) if n_tok else None,
              "requests_without_token_report": n - n_tok,
              "estimated_cost": cost,
              "requests_without_cost": n - n_cost}
    worst = max((q for q in quotas if q["percent"] is not None), key=lambda q: q["percent"], default=None)
    nudge = worst if worst and worst["percent"] >= threshold else None
    return {"as_of": now.isoformat(), "threshold": threshold, "wallet": bal, "quotas": quotas,
            "tokens": tokens, "financials": financials, "nudge": nudge}
