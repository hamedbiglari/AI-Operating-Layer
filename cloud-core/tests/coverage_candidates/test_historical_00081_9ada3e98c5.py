from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.models.coupon import Coupon
from app.services import coupon_service, wallet_finance_service


def _coupon(db, org=None, *, code="SAVE", **overrides):
    values = {
        "code": code,
        "name": f"Coupon {code}",
        "organization_id": org,
        "discount_type": "percent",
        "discount_value": 10,
        "starts_at": datetime.now(timezone.utc) - timedelta(days=1),
    }
    values.update(overrides)
    coupon = Coupon(**values)
    db.add(coupon)
    db.flush()
    return coupon


def _account_ids(account):
    return UUID(account["organization"]["id"]), UUID(account["user"]["id"])


def _reserve(db, account, *, code, key="test-coupon-request"):
    org_id, user_id = _account_ids(account)
    return wallet_finance_service.create_finance_request(
        db,
        organization_id=org_id,
        user_id=user_id,
        request_type="top_up",
        amount_cents=1000,
        idempotency_key=key,
        coupon_code=code,
    )


@pytest.mark.parametrize("amount_cents", [0, -1])
def test_quote_coupon_rejects_non_positive_amount(db_session, register_org, amount_cents):
    org_id, user_id = _account_ids(register_org())
    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session,
            code="SAVE",
            amount_cents=amount_cents,
            user_id=user_id,
            organization_id=org_id,
        )
    assert error.value.status_code == 422
    assert error.value.detail == "Top-up amount must be positive."


def test_quote_coupon_enforces_minimum_amount(db_session, register_org):
    account = register_org()
    org_id, user_id = _account_ids(account)
    _coupon(db_session, org_id, min_amount_cents=500)

    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session,
            code="SAVE",
            amount_cents=499,
            user_id=user_id,
            organization_id=org_id,
        )

    assert error.value.status_code == 422
    assert error.value.detail == "This code requires a higher top-up amount."


def test_quote_coupon_counts_redemptions_below_max(db_session, register_org):
    account = register_org()
    org_id, user_id = _account_ids(account)
    _coupon(db_session, org_id, max_redemptions=2, per_user_limit=2)
    _reserve(db_session, account, code="SAVE")

    quote = coupon_service.quote_coupon(
        db_session,
        code="SAVE",
        amount_cents=1000,
        user_id=user_id,
        organization_id=org_id,
    )

    assert quote["discount_cents"] == 100
    assert quote["payment_amount_cents"] == 900


def test_quote_coupon_rejects_at_max_redemptions(db_session, register_org):
    account = register_org()
    org_id, user_id = _account_ids(account)
    _coupon(db_session, org_id, max_redemptions=1, per_user_limit=1)
    _reserve(db_session, account, code="SAVE")

    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session,
            code="SAVE",
            amount_cents=1000,
            user_id=user_id,
            organization_id=org_id,
        )

    assert error.value.status_code == 409
    assert error.value.detail == "This discount code has reached its redemption limit."


def test_quote_coupon_can_skip_limit_checks(db_session, register_org):
    account = register_org()
    org_id, user_id = _account_ids(account)
    _coupon(db_session, org_id, max_redemptions=1, per_user_limit=1)
    _reserve(db_session, account, code="SAVE")

    quote = coupon_service.quote_coupon(
        db_session,
        code="SAVE",
        amount_cents=1000,
        user_id=user_id,
        organization_id=org_id,
        check_limits=False,
    )

    assert quote["discount_cents"] == 100
    assert quote["payment_amount_cents"] == 900


@pytest.mark.parametrize(
    ("discount_type", "discount_value", "amount_cents"),
    [("percent", 1, 1), ("fixed", 1, 1)],
)
def test_quote_coupon_rejects_zero_discount(
    db_session, register_org, discount_type, discount_value, amount_cents
):
    account = register_org()
    org_id, user_id = _account_ids(account)
    _coupon(
        db_session,
        org_id,
        discount_type=discount_type,
        discount_value=discount_value,
    )

    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session,
            code="SAVE",
            amount_cents=amount_cents,
            user_id=user_id,
            organization_id=org_id,
        )

    assert error.value.status_code == 422
    assert error.value.detail == "This code cannot be applied to that amount."
