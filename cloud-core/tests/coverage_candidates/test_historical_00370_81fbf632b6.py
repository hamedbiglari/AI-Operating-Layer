"""Regression coverage for billing webhook payload size enforcement."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import settings
from app.services import billing_service

W = "/api/v1/billing"
SECRET = "whsec_test_only_not_a_real_secret"
MAX_WEBHOOK_BYTES = 64 * 1024


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sandbox")
    monkeypatch.setattr(settings, "PAYMENT_WEBHOOK_SECRET", SecretStr(SECRET))


def _post_signed_webhook(client: TestClient, body: bytes, *, provider: str = "sandbox"):
    timestamp = str(int(time.time()))
    signature = billing_service.sign(SECRET, timestamp, body)
    return client.post(
        f"{W}/webhooks/{provider}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": signature,
        },
    )


def test_webhook_rejects_payload_larger_than_64_kib(client: TestClient, sandbox) -> None:
    body = b"x" * (MAX_WEBHOOK_BYTES + 1)

    response = _post_signed_webhook(client, body)

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"] == {
        "code": "HTTP_ERROR",
        "message": "Payload too large.",
    }
    assert payload["request_id"]


def test_webhook_size_guard_allows_exact_64_kib_payload_through(client: TestClient, sandbox) -> None:
    body = b" " * MAX_WEBHOOK_BYTES

    response = _post_signed_webhook(client, body)

    assert response.status_code == 400
    assert response.status_code != 413
