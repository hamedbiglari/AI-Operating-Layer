"""Regression coverage for tenant-scoped payment listing by wallet."""
from __future__ import annotations

import uuid

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.models.user import User
from app.security.dependencies import get_current_user
from app.services import billing_service

W = "/api/v1/billing"


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sandbox")
    monkeypatch.setattr(
        settings,
        "PAYMENT_WEBHOOK_SECRET",
        SecretStr("whsec_test_only_not_a_real_secret"),
    )


def _key():
    return f"idem-{uuid.uuid4().hex}"


def test_payments_for_non_admin_are_filtered_to_users_wallet(
    client, db_session, register_org, sandbox
):
    owner = register_org()
    org_id = owner["organization"]["id"]

    owner_payment_response = client.post(
        f"{W}/payments",
        headers=owner["headers"],
        json={"amount_cents": 2500, "idempotency_key": _key()},
    )
    assert owner_payment_response.status_code == 201
    owner_payment_id = owner_payment_response.json()["id"]

    viewer_response = client.post(
        "/api/v1/users",
        headers=owner["headers"],
        json={
            "email": f"viewer-{uuid.uuid4().hex}@example.dev",
            "name": "Viewer",
            "password": "supersecret123",
            "role": "viewer",
        },
    )
    assert viewer_response.status_code == 201
    viewer_id = uuid.UUID(viewer_response.json()["id"])

    db_session.expire_all()
    viewer = db_session.get(User, viewer_id)
    assert viewer is not None
    assert viewer.organization_id == uuid.UUID(org_id)

    viewer_payment, created = billing_service.create_payment(
        db_session,
        organization_id=viewer.organization_id,
        user_id=viewer.id,
        amount_cents=700,
        idempotency_key=_key(),
    )
    assert created is True
    db_session.commit()
    viewer_payment_id = str(viewer_payment.id)

    owner_listing = client.get(f"{W}/payments", headers=owner["headers"])
    assert owner_listing.status_code == 200
    assert owner_listing.json()["total"] == 2

    client.app.dependency_overrides[get_current_user] = lambda: viewer
    try:
        viewer_listing = client.get(f"{W}/payments")
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)

    assert viewer_listing.status_code == 200
    body = viewer_listing.json()
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [viewer_payment_id]
    assert owner_payment_id not in [item["id"] for item in body["items"]]
