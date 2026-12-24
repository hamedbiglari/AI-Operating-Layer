"""Behavioral edges for wallet reservations, payments, and webhooks."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.models.billing_wallet import Payment, WalletReservation
from app.services import billing_service


def _identity(account):
    return UUID(account["organization"]["id"]), UUID(account["user"]["id"])


def test_amount_validation_rejects_non_cents_values():
    with pytest.raises(HTTPException) as string_amount:
        billing_service._amount("100")
    assert string_amount.value.status_code == 422
    with pytest.raises(HTTPException) as too_small:
        billing_service._amount(0)
    assert too_small.value.status_code == 422
    with pytest.raises(HTTPException) as too_large:
        billing_service._amount(billing_service.MAX_AMOUNT_CENTS + 1)
    assert too_large.value.status_code == 422


def test_wallet_requires_an_owner_in_the_same_tenant(db_session):
    with pytest.raises(HTTPException) as missing:
        billing_service.wallet(db_session, uuid4(), uuid4())
    assert missing.value.status_code == 404


def test_reserve_rejects_cross_wallet_and_amount_replays(client, db_session, funded_register_org):
    owner = funded_register_org()
    owner_org, owner_user = _identity(owner)
    reservation = billing_service.reserve(
        db_session, organization_id=owner_org, user_id=owner_user,
        amount_cents=500, reference="edge", idempotency_key="reserve-edge-replay",
    )
    second = client.post("/api/v1/users", headers=owner["headers"], json={
        "email": "second-reserve@example.dev", "name": "Second", "password": "supersecret123", "role": "viewer",
    })
    assert second.status_code == 201
    second_user = UUID(second.json()["id"])
    billing_service.wallet(db_session, owner_org, second_user)
    with pytest.raises(HTTPException) as cross_wallet:
        billing_service.reserve(
            db_session, organization_id=owner_org, user_id=second_user,
            amount_cents=500, reference="edge", idempotency_key="reserve-edge-replay",
        )
    assert cross_wallet.value.status_code == 404
    with pytest.raises(HTTPException) as amount_replay:
        billing_service.reserve(
            db_session, organization_id=owner_org, user_id=owner_user,
            amount_cents=501, reference="edge", idempotency_key="reserve-edge-replay",
        )
    assert amount_replay.value.status_code == 409
    assert reservation.status == "held"


def test_settle_handles_released_and_over_reserved_without_commit(db_session, funded_register_org):
    org_id, user_id = _identity(funded_register_org())
    reservation = billing_service.reserve(
        db_session, organization_id=org_id, user_id=user_id,
        amount_cents=500, reference="edge", idempotency_key="settle-edge-held",
    )
    over = billing_service.settle(
        db_session, organization_id=org_id, user_id=user_id,
        reservation_id=reservation.id, actual_cents=501, commit=False,
    )
    assert over is None
    reservation.status = "released"
    db_session.flush()
    with pytest.raises(HTTPException) as released:
        billing_service.settle(
            db_session, organization_id=org_id, user_id=user_id,
            reservation_id=reservation.id, actual_cents=100,
        )
    assert released.value.status_code == 409


def test_settle_accepts_zero_and_already_settled_replay(db_session, funded_register_org):
    org_id, user_id = _identity(funded_register_org())
    reservation = billing_service.reserve(
        db_session, organization_id=org_id, user_id=user_id,
        amount_cents=500, reference="edge", idempotency_key="settle-edge-zero",
    )
    settled = billing_service.settle(
        db_session, organization_id=org_id, user_id=user_id,
        reservation_id=reservation.id, actual_cents=0,
    )
    assert settled.settled_cents == 0
    replay = billing_service.settle(
        db_session, organization_id=org_id, user_id=user_id,
        reservation_id=reservation.id, actual_cents=0, commit=False,
    )
    assert replay is settled
    with pytest.raises(HTTPException) as conflict:
        billing_service.settle(
            db_session, organization_id=org_id, user_id=user_id,
            reservation_id=reservation.id, actual_cents=1,
        )
    assert conflict.value.status_code == 409


def test_release_returns_already_released_and_rejects_settled(db_session, funded_register_org):
    org_id, user_id = _identity(funded_register_org())
    reservation = billing_service.reserve(
        db_session, organization_id=org_id, user_id=user_id,
        amount_cents=500, reference="edge", idempotency_key="release-edge-held",
    )
    billing_service.release(db_session, organization_id=org_id, user_id=user_id, reservation_id=reservation.id)
    replay = billing_service.release(db_session, organization_id=org_id, user_id=user_id, reservation_id=reservation.id)
    assert replay.status == "released"
    settled = billing_service.reserve(
        db_session, organization_id=org_id, user_id=user_id,
        amount_cents=500, reference="edge", idempotency_key="release-edge-settled",
    )
    billing_service.settle(db_session, organization_id=org_id, user_id=user_id, reservation_id=settled.id, actual_cents=0)
    with pytest.raises(HTTPException) as conflict:
        billing_service.release(db_session, organization_id=org_id, user_id=user_id, reservation_id=settled.id)
    assert conflict.value.status_code == 409


def test_provider_status_unknown_provider_is_honest(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "stripe")
    status = billing_service.provider_status()
    assert status["provider"] == "stripe"
    assert status["status"] == "BLOCKED_EXTERNAL_DEPENDENCY"
    assert "no automated adapter" in status["detail"]


def test_create_payment_rejects_cross_wallet_and_amount_replays(client, db_session, register_org, monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sandbox")
    owner = register_org()
    owner_org, owner_user = _identity(owner)
    payment, created = billing_service.create_payment(
        db_session, organization_id=owner_org, user_id=owner_user,
        amount_cents=1000, idempotency_key="payment-edge-replay",
    )
    assert created is True and payment.status == "pending"
    second = client.post("/api/v1/users", headers=owner["headers"], json={
        "email": "second-payment@example.dev", "name": "Second", "password": "supersecret123", "role": "viewer",
    })
    assert second.status_code == 201
    second_user = UUID(second.json()["id"])
    billing_service.wallet(db_session, owner_org, second_user)
    with pytest.raises(HTTPException) as cross_wallet:
        billing_service.create_payment(
            db_session, organization_id=owner_org, user_id=second_user,
            amount_cents=1000, idempotency_key="payment-edge-replay",
        )
    assert cross_wallet.value.status_code == 404
    with pytest.raises(HTTPException) as amount_replay:
        billing_service.create_payment(
            db_session, organization_id=owner_org, user_id=owner_user,
            amount_cents=1001, idempotency_key="payment-edge-replay",
        )
    assert amount_replay.value.status_code == 409


def test_webhook_unconfigured_malformed_and_failed_event(db_session, register_org, monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_WEBHOOK_SECRET", SecretStr("whsec-edge"))
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "stripe")
    with pytest.raises(HTTPException) as unconfigured:
        billing_service.handle_webhook(
            db_session, provider="sandbox", body=b"{}", signature="x", timestamp=str(int(time.time())),
        )
    assert unconfigured.value.status_code == 503

    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sandbox")
    timestamp = str(int(time.time()))
    malformed = b"not-json"
    signature = billing_service.sign("whsec-edge", timestamp, malformed)
    with pytest.raises(HTTPException) as bad_payload:
        billing_service.handle_webhook(
            db_session, provider="sandbox", body=malformed, signature=signature, timestamp=timestamp,
        )
    assert bad_payload.value.status_code == 400

    org_id, user_id = _identity(register_org())
    payment, _ = billing_service.create_payment(
        db_session, organization_id=org_id, user_id=user_id,
        amount_cents=1000, idempotency_key="payment-edge-webhook",
    )
    event = {
        "id": "evt-edge-failed",
        "type": "payment.failed",
        "data": {"provider_payment_id": payment.provider_payment_id, "reason": "card declined"},
    }
    body = json.dumps(event).encode()
    result = billing_service.handle_webhook(
        db_session, provider="sandbox", body=body,
        signature=billing_service.sign("whsec-edge", timestamp, body), timestamp=timestamp,
    )
    assert result["status"] == "failed"
    db_session.refresh(payment)
    assert payment.status == "failed" and payment.failure_reason == "card declined"
