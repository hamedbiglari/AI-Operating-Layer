"""Regression tests for renewal notice rechecks and manual reconciliation."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.billing_wallet import Payment
from app.models.coupon import Coupon, CouponRedemption
from app.models.wallet_finance import WalletFinanceRequest, WalletRenewalPlan
from app.services import wallet_finance_service as finance


@pytest.fixture
def owner_scope(register_org):
    account = register_org()
    return {
        "organization_id": UUID(account["organization"]["id"]),
        "user_id": UUID(account["user"]["id"]),
    }


@pytest.fixture
def renewal_plan(db_session, owner_scope, monkeypatch):
    setup_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(finance, "_now", lambda: setup_time)
    return finance.save_renewal_plan(
        db_session, **owner_scope, enabled=True, amount_cents=2500,
        renewal_day=28, notice_days=5,
    )


@pytest.mark.parametrize("remove_plan", [False, True], ids=["disabled", "deleted"])
def test_due_notice_rechecks_plan_after_wallet_lock(
    db_session, owner_scope, renewal_plan, monkeypatch, remove_plan,
):
    notice_start = renewal_plan["next_due_at"] - timedelta(days=renewal_plan["notice_days"])
    monkeypatch.setattr(finance, "_now", lambda: notice_start)
    real_wallet = finance.billing.wallet
    lock_calls = []

    def wallet_with_plan_change(db, organization_id, user_id, *, lock=False):
        wallet = real_wallet(db, organization_id, user_id, lock=lock)
        if lock:
            lock_calls.append((organization_id, user_id))
            plan = db.get(WalletRenewalPlan, renewal_plan["id"])
            assert plan is not None and plan.enabled is True
            # Apply the change between the unlocked observation and the locked reread.
            if remove_plan:
                db.delete(plan)
            else:
                plan.enabled = False
            db.flush()
        return wallet

    monkeypatch.setattr(finance.billing, "wallet", wallet_with_plan_change)

    result = finance.check_renewal_notice(db_session, **owner_scope)

    assert lock_calls == [(owner_scope["organization_id"], owner_scope["user_id"])]
    if remove_plan:
        expected_plan = {
            "enabled": False,
            "amount_cents": None,
            "currency": renewal_plan["currency"],
            "renewal_day": 1,
            "notice_days": 5,
            "next_due_at": None,
        }
    else:
        expected_plan = {**renewal_plan, "enabled": False}
    assert result == {"notice_due": False, "request": None, "plan": expected_plan}
    assert db_session.scalars(select(WalletFinanceRequest.id).where(
        WalletFinanceRequest.organization_id == owner_scope["organization_id"],
        WalletFinanceRequest.request_type == "renewal",
    )).all() == []


def test_due_notice_at_window_start_creates_only_one_request(
    db_session, owner_scope, renewal_plan, monkeypatch,
):
    due_at = renewal_plan["next_due_at"]
    notice_start = due_at - timedelta(days=renewal_plan["notice_days"])
    monkeypatch.setattr(finance, "_now", lambda: notice_start)

    first = finance.check_renewal_notice(db_session, **owner_scope)
    second = finance.check_renewal_notice(db_session, **owner_scope)

    assert first["notice_due"] is True
    assert first["plan"] == renewal_plan
    request = first["request"]
    assert request["request_type"] == "renewal"
    assert request["amount_cents"] == renewal_plan["amount_cents"]
    assert request["billing_period"] == due_at.strftime("%Y-%m")
    assert request["due_at"] == due_at
    assert second["notice_due"] is True
    assert second["request"]["id"] == request["id"]
    assert db_session.scalars(select(WalletFinanceRequest.id).where(
        WalletFinanceRequest.organization_id == owner_scope["organization_id"],
        WalletFinanceRequest.request_type == "renewal",
    )).all() == [request["id"]]


def test_top_up_reconciliation_preserves_coupon_and_blocks_duplicate_payment(
    db_session, owner_scope,
):
    organization_id = owner_scope["organization_id"]
    coupon = Coupon(
        code=f"SAVE-{uuid4().hex[:12].upper()}", name="Ten percent",
        organization_id=organization_id, discount_type="percent", discount_value=10,
        starts_at=datetime.now(timezone.utc) - timedelta(days=1),
    )
    db_session.add(coupon)
    db_session.flush()
    first = finance.create_finance_request(
        db_session, **owner_scope, request_type="top_up", amount_cents=1000,
        idempotency_key="coupon-top-up", coupon_code=coupon.code,
    )
    reference = f"PAY-{uuid4().hex}"
    review = {
        "organization_id": organization_id,
        "actor_user_id": owner_scope["user_id"],
        "action": "complete",
        "external_reference": reference,
        "note": None,
    }

    completed = finance.review_finance_request(db_session, request_id=first["id"], **review)

    assert completed["status"] == "completed"
    assert completed["amount_cents"] == 1000
    assert completed["discount_cents"] == 100
    assert completed["payment_amount_cents"] == 900
    assert completed["coupon_id"] == coupon.id
    redemption = db_session.scalars(select(CouponRedemption).where(
        CouponRedemption.finance_request_id == first["id"],
    )).one()
    assert redemption.status == "redeemed"
    payment = db_session.scalars(select(Payment).where(
        Payment.organization_id == organization_id,
        Payment.provider == "manual",
        Payment.provider_payment_id == f"manual:{organization_id}:{reference}",
    )).one()
    assert payment.amount_cents == 900
    assert payment.status == "succeeded"

    second = finance.create_finance_request(
        db_session, **owner_scope, request_type="top_up", amount_cents=1000,
        idempotency_key="duplicate-payment-top-up",
    )
    with pytest.raises(HTTPException) as conflict:
        finance.review_finance_request(db_session, request_id=second["id"], **review)
    assert conflict.value.status_code == 409
    assert conflict.value.detail == "That external payment reference has already been reconciled."
