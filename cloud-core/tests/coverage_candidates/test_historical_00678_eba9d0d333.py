"""Regression coverage for withdrawal request creation in app/api/v1/billing.py."""
from __future__ import annotations

import uuid


WALLET_API = "/api/v1/billing"


def test_create_withdrawal_request_holds_funds_and_returns_created_request(
    client, funded_register_org
) -> None:
    owner = funded_register_org()
    headers = owner["headers"]

    before = client.get(f"{WALLET_API}/wallet", headers=headers)
    assert before.status_code == 200
    available_before = before.json()["available_cents"]
    amount = 500
    assert available_before >= amount

    response = client.post(
        f"{WALLET_API}/wallet/withdrawal-requests",
        headers=headers,
        json={
            "amount_cents": amount,
            "idempotency_key": f"withdrawal-{uuid.uuid4().hex}",
            "customer_note": "regression withdrawal request",
        },
    )

    assert response.status_code == 201
    created = response.json()
    assert created["id"]
    assert created["amount_cents"] == amount
    assert created["request_type"] == "withdrawal"

    after = client.get(f"{WALLET_API}/wallet", headers=headers)
    assert after.status_code == 200
    assert after.json()["available_cents"] == available_before - amount
