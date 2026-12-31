"""Additional behavioral edges for wallet finance requests and renewals."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.coupon import Coupon, CouponRedemption
from app.models.wallet_finance import WalletFinanceRequest, WalletRenewalPlan
from app.services import wallet_finance_service as finance


def _identity(account):
    return UUID(account["organization"]["id"]), UUID(account["user"]["id"])


def _coupon(db, org=None, code="EDGE10"):
    db.add(Coupon(
        code=code, name="Ten percent", organization_id=org,
        discount_type="percent", discount_value=10,
        starts_at=datetime.now(timezone.utc) - timedelta(days=1),
    ))
    db.flush()


def test_renewal_due_helpers_cover_non_year_end_branches():
    january = datetime(2026, 1, 15, tzinfo=timezone.utc)
    assert finance._next_due(january, 10) == datetime(2026, 2, 10, tzinfo=timezone.utc)
    assert finance._next_due_after(
        datetime(2026, 1, 1, tzinfo=timezone.utc), 15,
    ) == datetime(2026, 2, 15, tzinfo=timezone.utc)


def test_get_renewal_plan_without_plan_returns_safe_defaults(db_session, register_org):
    org_id, user_id = _identity(register_org())
    plan = finance.get_renewal_plan(db_session, organization_id=org_id, user_id=user_id)
    assert plan == {
        "enabled": False,
        "amount_cents": None,
        "currency": "USD",
        "renewal_day": 1,
        "notice_days": 5,
        "next_due_at": None,
    }


def test_save_renewal_plan_updates_existing_rows_for_changed_and_unchanged_days(db_session, register_org):
    org_id, user_id = _identity(register_org())
    finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=True, amount_cents=2500, renewal_day=28, notice_days=5,
    )
    unchanged = finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=True, amount_cents=3000, renewal_day=28, notice_days=5,
    )
    assert unchanged["amount_cents"] == 3000
    changed = finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=True, amount_cents=3000, renewal_day=27, notice_days=6,
    )
    assert changed["renewal_day"] == 27 and changed["notice_days"] == 6


def test_check_renewal_notice_without_plan_disabled_and_before_window(db_session, register_org, monkeypatch):
    org_id, user_id = _identity(register_org())
    monkeypatch.setattr(finance, "_now", lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)["notice_due"] is False
    finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=False, amount_cents=2500, renewal_day=28, notice_days=30,
    )
    assert finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)["notice_due"] is False
    finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=True, amount_cents=2500, renewal_day=28, notice_days=5,
    )
    assert finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)["notice_due"] is False


def test_check_renewal_notice_second_lock_read_can_still_be_early(db_session, register_org, monkeypatch):
    org_id, user_id = _identity(register_org())
    monkeypatch.setattr(finance, "_now", lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=True, amount_cents=2500, renewal_day=28, notice_days=5,
    )
    times = iter((datetime(2026, 1, 24, tzinfo=timezone.utc), datetime(2026, 1, 1, tzinfo=timezone.utc)))
    monkeypatch.setattr(finance, "_now", lambda: next(times))
    result = finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)
    assert result["notice_due"] is False and result["request"] is None


def test_advance_renewal_period_skips_missing_or_mismatched_plan(db_session, register_org):
    org_id, user_id = _identity(register_org())
    request = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="renewal",
        amount_cents=2500, idempotency_key="renewal-edge-001",
        billing_period="2099-01", due_at=datetime(2099, 1, 28, tzinfo=timezone.utc),
    )
    row = db_session.get(WalletFinanceRequest, UUID(str(request["id"])))
    finance._advance_renewal_period(db_session, row=row, actor_user_id=user_id, outcome="completed")
    assert db_session.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == org_id,
        WalletRenewalPlan.user_id == user_id,
    )) is None


def test_cancel_finance_request_rejects_missing_and_nonpending_requests(db_session, register_org):
    org_id, user_id = _identity(register_org())
    with pytest.raises(HTTPException) as missing:
        finance.cancel_finance_request(
            db_session, organization_id=org_id, user_id=user_id,
            request_id=uuid4(), can_manage_all=False,
        )
    assert missing.value.status_code == 404
    request = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1000, idempotency_key="cancel-topup-001",
    )
    cancelled = finance.cancel_finance_request(
        db_session, organization_id=org_id, user_id=user_id,
        request_id=UUID(str(request["id"])), can_manage_all=False,
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(HTTPException) as replay:
        finance.cancel_finance_request(
            db_session, organization_id=org_id, user_id=user_id,
            request_id=UUID(str(request["id"])), can_manage_all=False,
        )
    assert replay.value.status_code == 409


def test_review_finance_request_validates_action_presence_and_reference_length(db_session, register_org):
    org_id, user_id = _identity(register_org())
    request = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1000, idempotency_key="review-edge-001",
    )
    with pytest.raises(HTTPException) as action:
        finance.review_finance_request(
            db_session, organization_id=org_id, actor_user_id=user_id,
            request_id=UUID(str(request["id"])), action="hold", external_reference=None, note=None,
        )
    assert action.value.status_code == 422
    with pytest.raises(HTTPException) as missing:
        finance.review_finance_request(
            db_session, organization_id=org_id, actor_user_id=user_id,
            request_id=uuid4(), action="complete", external_reference="REF", note=None,
        )
    assert missing.value.status_code == 404
    with pytest.raises(HTTPException) as long_ref:
        finance.review_finance_request(
            db_session, organization_id=org_id, actor_user_id=user_id,
            request_id=UUID(str(request["id"])), action="complete", external_reference="R" * 201, note=None,
        )
    assert long_ref.value.status_code == 422


def test_coupon_redemption_settles_as_redeemed_or_released(db_session, register_org):
    redeem_org, redeem_user = _identity(register_org())
    _coupon(db_session, redeem_org, code="EDGE10A")
    redeem_request = finance.create_finance_request(
        db_session, organization_id=redeem_org, user_id=redeem_user, request_type="top_up",
        amount_cents=1000, idempotency_key="coupon-edge-redeem", coupon_code="EDGE10A",
    )
    redeem_row = db_session.get(WalletFinanceRequest, UUID(str(redeem_request["id"])))
    finance._settle_coupon_redemption(db_session, redeem_row, completed=True)
    redeemed = db_session.scalar(select(CouponRedemption).where(
        CouponRedemption.finance_request_id == redeem_row.id,
    ))
    assert redeemed.status == "redeemed" and redeemed.redeemed_at is not None

    release_org, release_user = _identity(register_org())
    _coupon(db_session, release_org, code="EDGE10B")
    release_request = finance.create_finance_request(
        db_session, organization_id=release_org, user_id=release_user, request_type="top_up",
        amount_cents=1000, idempotency_key="coupon-edge-release", coupon_code="EDGE10B",
    )
    release_row = db_session.get(WalletFinanceRequest, UUID(str(release_request["id"])))
    finance._settle_coupon_redemption(db_session, release_row, completed=False)
    released = db_session.scalar(select(CouponRedemption).where(
        CouponRedemption.finance_request_id == release_row.id,
    ))
    assert released.status == "released" and released.redeemed_at is None


def test_review_coupon_topup_records_discount_and_duplicate_reference_conflicts(db_session, register_org):
    org_id, user_id = _identity(register_org())
    _coupon(db_session, org_id)
    first = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1000, idempotency_key="coupon-review-001", coupon_code="EDGE10",
    )
    completed = finance.review_finance_request(
        db_session, organization_id=org_id, actor_user_id=user_id,
        request_id=UUID(str(first["id"])), action="complete", external_reference="PAY-EDGE-1", note=None,
    )
    assert completed["status"] == "completed" and completed["discount_cents"] == 100
    second = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1000, idempotency_key="coupon-review-002",
    )
    with pytest.raises(HTTPException) as conflict:
        finance.review_finance_request(
            db_session, organization_id=org_id, actor_user_id=user_id,
            request_id=UUID(str(second["id"])), action="complete", external_reference="PAY-EDGE-1", note=None,
        )
    assert conflict.value.status_code == 409


def test_reject_renewal_request_advances_period_when_plan_matches(db_session, register_org, monkeypatch):
    org_id, user_id = _identity(register_org())
    monkeypatch.setattr(finance, "_now", lambda: datetime(2026, 12, 16, tzinfo=timezone.utc))
    finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id,
        enabled=True, amount_cents=2500, renewal_day=28, notice_days=5,
    )
    db_session.query(WalletRenewalPlan).filter_by(organization_id=org_id, user_id=user_id).update(
        {WalletRenewalPlan.next_due_at: datetime(2026, 12, 20, tzinfo=timezone.utc)}
    )
    due = finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)
    rejected = finance.review_finance_request(
        db_session, organization_id=org_id, actor_user_id=user_id,
        request_id=UUID(str(due["request"]["id"])), action="reject", external_reference=None, note="not now",
    )
    assert rejected["status"] == "rejected"
    plan = db_session.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == org_id,
        WalletRenewalPlan.user_id == user_id,
    ))
    assert plan.next_due_at == datetime(2027, 1, 28, tzinfo=timezone.utc)
