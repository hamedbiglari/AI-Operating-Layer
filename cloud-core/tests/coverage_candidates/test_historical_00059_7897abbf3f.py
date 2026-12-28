"""Database-backed regressions for platform coupon creation and validation."""

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.coupon import Coupon
from app.models.platform_admin import PlatformAdmin
from app.security import rate_limit
from app.workers.tasks import dispatch_email_outbox


COUPONS_URL = "/api/v1/admin/billing/coupons"
START = "2030-01-01T10:00:00+00:00"
END = "2030-02-01T10:00:00+00:00"
DUPLICATE_MESSAGE = "A discount code with this value already exists."
SCHEDULE_MESSAGE = "The end date must be after the start date."


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Replace the shared Redis cleanup with an offline limiter dependency."""
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: None)


@pytest.fixture
def coupon_admin(register_org, db_session, monkeypatch):
    with monkeypatch.context() as external_services:
        external_services.setattr(dispatch_email_outbox, "delay", lambda: None)
        org = register_org(email=f"coupon-{uuid4().hex}@example.com")

    user_id = UUID(org["user"]["id"])
    organization_id = UUID(org["organization"]["id"])
    db_session.add(PlatformAdmin(user_id=user_id, organization_id=organization_id))
    db_session.commit()
    return org["headers"], user_id, organization_id


@pytest.fixture
def coupon_payload():
    return {
        "code": f" test-{uuid4().hex[:12]} ",
        "name": "Scheduled coupon",
        "discount_type": "percent",
        "discount_value": 95,
        "min_amount_cents": 1500,
        "starts_at": START,
        "ends_at": END,
        "active": False,
        "max_redemptions": 25,
        "per_user_limit": 2,
    }


def assert_api_error(response, status, code, message):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"] == {"code": code, "message": message}
    assert body["request_id"]
    return body


@pytest.mark.parametrize("ends_at", [END, None], ids=["scheduled", "open-ended"])
def test_create_coupon_persists_normalized_coupon_and_audit(
    client, db_session, coupon_admin, coupon_payload, ends_at
):
    headers, user_id, organization_id = coupon_admin
    payload = {**coupon_payload, "ends_at": ends_at}
    expected_code = payload["code"].strip().upper()
    expected_end = datetime.fromisoformat(ends_at) if ends_at else None

    response = client.post(COUPONS_URL, headers=headers, json=payload)

    assert response.status_code == 201, response.text
    body = response.json()
    coupon_id = UUID(body["id"])
    assert body["code"] == expected_code
    assert body["currency"] == settings.WALLET_CURRENCY
    assert datetime.fromisoformat(body["starts_at"]) == datetime.fromisoformat(START)
    if expected_end is None:
        assert body["ends_at"] is None
    else:
        assert datetime.fromisoformat(body["ends_at"]) == expected_end

    db_session.expire_all()
    row = db_session.get(Coupon, coupon_id)
    assert row is not None
    assert row.code == expected_code
    assert row.created_by_user_id == user_id
    assert row.organization_id is None
    assert row.starts_at == datetime.fromisoformat(START)
    assert row.ends_at == expected_end
    for field in (
        "name", "discount_type", "discount_value", "min_amount_cents",
        "active", "max_redemptions", "per_user_limit",
    ):
        assert body[field] == getattr(row, field) == payload[field]

    audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action == "coupon.created", AuditLog.resource_id == coupon_id
        )
    ).one()
    assert audit.organization_id == organization_id
    assert audit.user_id == user_id
    assert audit.resource_type == "coupon"
    assert audit.new_value == {
        "code": expected_code,
        "discount_type": "percent",
        "discount_value": 95,
        "starts_at": START,
        "ends_at": ends_at,
    }


def test_create_coupon_rejects_normalized_duplicate(
    client, db_session, coupon_admin, coupon_payload
):
    headers, user_id, _ = coupon_admin
    created = client.post(COUPONS_URL, headers=headers, json=coupon_payload)
    assert created.status_code == 201, created.text
    coupon_id = UUID(created.json()["id"])
    normalized_code = coupon_payload["code"].strip().upper()
    duplicate = {**coupon_payload, "code": normalized_code, "name": "Replacement coupon"}

    response = client.post(COUPONS_URL, headers=headers, json=duplicate)

    assert_api_error(response, 409, "CONFLICT", DUPLICATE_MESSAGE)
    row = db_session.scalars(select(Coupon).where(Coupon.code == normalized_code)).one()
    assert row.id == coupon_id
    assert row.name == coupon_payload["name"]
    assert db_session.scalars(
        select(AuditLog.resource_id).where(
            AuditLog.user_id == user_id, AuditLog.action == "coupon.created"
        )
    ).all() == [coupon_id]


def test_create_coupon_rolls_back_coupon_and_audit_on_commit_integrity_error(
    client, db_session, coupon_admin, coupon_payload, monkeypatch
):
    headers, user_id, _ = coupon_admin
    normalized_code = coupon_payload["code"].strip().upper()
    coupon_query = select(Coupon.id).where(Coupon.code == normalized_code)
    audit_query = select(AuditLog.resource_id).where(
        AuditLog.user_id == user_id, AuditLog.action == "coupon.created"
    )

    def fail_commit():
        staged_coupon_id = db_session.scalars(coupon_query).one()
        assert db_session.scalars(audit_query).one() == staged_coupon_id
        raise IntegrityError(None, None, RuntimeError("Injected commit-time constraint failure"))

    with monkeypatch.context() as fault:
        fault.setattr(db_session, "commit", fail_commit)
        response = client.post(COUPONS_URL, headers=headers, json=coupon_payload)

    assert_api_error(response, 409, "CONFLICT", DUPLICATE_MESSAGE)
    assert db_session.scalars(coupon_query).all() == []
    assert db_session.scalars(audit_query).all() == []

    retry = client.post(COUPONS_URL, headers=headers, json=coupon_payload)
    assert retry.status_code == 201, retry.text
    coupon_id = UUID(retry.json()["id"])
    assert db_session.scalars(coupon_query).one() == coupon_id
    assert db_session.scalars(audit_query).one() == coupon_id


def test_create_coupon_rejects_percent_above_limit(
    client, db_session, coupon_admin, coupon_payload
):
    headers, user_id, _ = coupon_admin
    response = client.post(
        COUPONS_URL, headers=headers, json={**coupon_payload, "discount_value": 96}
    )

    body = assert_api_error(response, 422, "VALIDATION_ERROR", "Request validation failed")
    assert any(
        error["loc"] == ["body"]
        and "Percent discounts must be from 1 to 95 percent." in error["msg"]
        for error in body["details"]
    )
    assert db_session.scalar(
        select(Coupon.id).where(Coupon.code == coupon_payload["code"].strip().upper())
    ) is None
    assert db_session.scalar(
        select(AuditLog.id).where(
            AuditLog.user_id == user_id, AuditLog.action == "coupon.created"
        )
    ) is None


def test_update_coupon_rejects_unknown_id(client, coupon_admin):
    headers, _, _ = coupon_admin
    response = client.patch(f"{COUPONS_URL}/{uuid4()}", headers=headers, json={"active": True})

    assert_api_error(response, 404, "NOT_FOUND", "Discount code not found.")


@pytest.mark.parametrize("field,value", [("starts_at", END), ("ends_at", START)])
def test_update_coupon_rejects_equal_dates_after_merging_with_saved_schedule(
    client, db_session, coupon_admin, coupon_payload, field, value
):
    headers, _, _ = coupon_admin
    created = client.post(COUPONS_URL, headers=headers, json=coupon_payload)
    assert created.status_code == 201, created.text
    coupon_id = UUID(created.json()["id"])

    response = client.patch(
        f"{COUPONS_URL}/{coupon_id}", headers=headers, json={field: value}
    )

    assert_api_error(response, 422, "VALIDATION_ERROR", SCHEDULE_MESSAGE)
    db_session.expire_all()
    row = db_session.get(Coupon, coupon_id)
    assert row is not None
    assert row.starts_at == datetime.fromisoformat(START)
    assert row.ends_at == datetime.fromisoformat(END)
    assert db_session.scalar(
        select(AuditLog.id).where(
            AuditLog.action == "coupon.updated", AuditLog.resource_id == coupon_id
        )
    ) is None
