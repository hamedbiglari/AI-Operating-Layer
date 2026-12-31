from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.coupon import Coupon, CouponRedemption
from app.services import billing_service, coupon_service, wallet_finance_service
from tests.conftest import bearer_header


def _coupon(db, org=None):
    db.add(Coupon(code="SAVE", name="Ten percent", organization_id=org,
                  discount_type="percent", discount_value=10,
                  starts_at=datetime.now(timezone.utc) - timedelta(days=1)))
    db.flush()


def _quote(client, headers):
    return client.post("/api/v1/billing/wallet/coupons/quote", headers=headers,
                       json={"amount_cents": 1000, "code": "save"})


def _reserve(db, account):
    return wallet_finance_service.create_finance_request(
        db, organization_id=UUID(account["organization"]["id"]), user_id=UUID(account["user"]["id"]),
        request_type="top_up", amount_cents=1000, idempotency_key="test-coupon-request", coupon_code="SAVE",
    )


def test_tenant_coupon_cannot_be_quoted_or_reserved_elsewhere(client, db_session, register_org):
    owner, other = register_org(), register_org()
    _coupon(db_session, UUID(owner["organization"]["id"]))
    assert _quote(client, owner["headers"]).json()["payment_amount_cents"] == 900
    assert _quote(client, other["headers"]).status_code == 422
    assert not coupon_service.campaign_coupon_available(db_session, "SAVE")
    with pytest.raises(HTTPException) as error:
        _reserve(db_session, other)
    assert error.value.status_code == 422
    assert db_session.scalar(select(CouponRedemption)) is None
    request = _reserve(db_session, owner)
    assert request["payment_amount_cents"] == 900
    assert _reserve(db_session, owner)["id"] == request["id"]
    assert _quote(client, owner["headers"]).status_code == 409


def test_platform_coupon_uses_each_wallet_currency_and_user_limit(client, db_session, register_org):
    owner, other = register_org(), register_org()
    org = UUID(owner["organization"]["id"])
    _coupon(db_session)
    billing_service.wallet(db_session, org, UUID(owner["user"]["id"])).currency = "EUR"
    db_session.flush()
    response = client.post("/api/v1/users", headers=owner["headers"], json={
        "email": "second@example.dev", "name": "Viewer", "password": "supersecret123", "role": "viewer",
    })
    assert response.status_code == 201
    uid = response.json()["id"]
    headers = bearer_header(user_id=uid, organization_id=str(org), role="viewer")
    billing_service.wallet(db_session, org, UUID(uid)).currency = "GBP"
    db_session.flush()
    assert _quote(client, owner["headers"]).json()["currency"] == "EUR"
    assert _quote(client, headers).json()["currency"] == "GBP"
    assert _quote(client, other["headers"]).json()["discount_cents"] == 100
    _reserve(db_session, owner)
    assert _quote(client, owner["headers"]).status_code == 409
    assert _quote(client, headers).status_code == 200

def test_quote_coupon_rejects_nonpositive_and_below_minimum_amount(db_session, register_org):
    account = register_org()
    org_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    _coupon(db_session, org_id)
    coupon = db_session.scalar(select(Coupon).where(Coupon.code == "SAVE"))
    coupon.min_amount_cents = 500
    db_session.flush()

    for amount in (0, -1):
        with pytest.raises(HTTPException) as error:
            coupon_service.quote_coupon(
                db_session, code="SAVE", amount_cents=amount,
                user_id=user_id, organization_id=org_id,
            )
        assert error.value.status_code == 422

    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session, code="SAVE", amount_cents=499,
            user_id=user_id, organization_id=org_id,
        )
    assert error.value.status_code == 422


def test_quote_coupon_global_limit_and_limit_bypass_are_explicit(db_session, register_org):
    account = register_org()
    org_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    _coupon(db_session, org_id)
    coupon = db_session.scalar(select(Coupon).where(Coupon.code == "SAVE"))
    coupon.max_redemptions = 1
    db_session.flush()

    _reserve(db_session, account)
    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session, code="SAVE", amount_cents=1000,
            user_id=user_id, organization_id=org_id,
        )
    assert error.value.status_code == 409

    quote = coupon_service.quote_coupon(
        db_session, code="SAVE", amount_cents=1000,
        user_id=user_id, organization_id=org_id, check_limits=False,
    )
    assert quote["discount_cents"] == 100
    assert quote["payment_amount_cents"] == 900


def test_quote_coupon_allows_redemptions_below_global_limit(db_session, register_org):
    account = register_org()
    org_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    _coupon(db_session, org_id)
    coupon = db_session.scalar(select(Coupon).where(Coupon.code == "SAVE"))
    coupon.max_redemptions = 2
    coupon.per_user_limit = 2
    db_session.flush()

    _reserve(db_session, account)
    quote = coupon_service.quote_coupon(
        db_session, code="SAVE", amount_cents=1000,
        user_id=user_id, organization_id=org_id,
    )
    assert quote["discount_cents"] == 100


def test_quote_coupon_rejects_discount_that_rounds_to_zero(db_session, register_org):
    account = register_org()
    org_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    _coupon(db_session, org_id)
    coupon = db_session.scalar(select(Coupon).where(Coupon.code == "SAVE"))
    coupon.discount_value = 1
    db_session.flush()

    with pytest.raises(HTTPException) as error:
        coupon_service.quote_coupon(
            db_session, code="SAVE", amount_cents=1,
            user_id=user_id, organization_id=org_id, lock=True,
        )
    assert error.value.status_code == 422
