"""Regression tests for tenant-scoped wallet ledger filtering."""
from __future__ import annotations

import uuid

import pytest
from pydantic import SecretStr

from app.core.config import settings

W = "/api/v1/billing"
SECRET = "whsec_test_only_not_a_real_secret"


@pytest.fixture()
def sandbox(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "sandbox")
    monkeypatch.setattr(settings, "PAYMENT_WEBHOOK_SECRET", SecretStr(SECRET))


def _key() -> str:
    return f"idem-{uuid.uuid4().hex}"


def _fund(client, org, cents: int):
    payment_response = client.post(
        f"{W}/payments",
        headers=org["headers"],
        json={"amount_cents": cents, "idempotency_key": _key()},
    )
    assert payment_response.status_code == 201, payment_response.text
    payment = payment_response.json()

    complete_response = client.post(
        f"{W}/payments/{payment['id']}/sandbox-complete",
        headers=org["headers"],
    )
    assert complete_response.status_code in (200, 201), complete_response.text
    assert complete_response.json()["status"] == "credited"
    return payment


def test_ledger_rejects_unsupported_entry_type(client, register_org, sandbox):
    org = register_org()

    response = client.get(
        f"{W}/wallet/ledger",
        headers=org["headers"],
        params={"entry_type": "not-a-real-ledger-type"},
    )

    assert response.status_code == 422


def test_ledger_filters_by_entry_type_without_changing_balance_snapshot(
    client, register_org, sandbox
):
    org = register_org()
    _fund(client, org, 1200)
    _fund(client, org, 800)

    unfiltered = client.get(
        f"{W}/wallet/ledger",
        headers=org["headers"],
        params={"limit": 100, "offset": 0},
    )
    assert unfiltered.status_code == 200, unfiltered.text
    unfiltered_body = unfiltered.json()
    assert unfiltered_body["total"] >= 2
    assert len(unfiltered_body["items"]) >= 2

    entry_type = unfiltered_body["items"][0]["entry_type"]
    expected_items = [
        item
        for item in unfiltered_body["items"]
        if item["entry_type"] == entry_type
    ]

    filtered = client.get(
        f"{W}/wallet/ledger",
        headers=org["headers"],
        params={"entry_type": entry_type, "limit": 100, "offset": 0},
    )
    assert filtered.status_code == 200, filtered.text
    filtered_body = filtered.json()

    assert filtered_body["total"] == len(expected_items)
    assert len(filtered_body["items"]) == len(expected_items)
    assert all(item["entry_type"] == entry_type for item in filtered_body["items"])

    unfiltered_by_id = {
        item["id"]: item for item in unfiltered_body["items"]
    }
    for item in filtered_body["items"]:
        assert (
            item["balance_after_cents"]
            == unfiltered_by_id[item["id"]]["balance_after_cents"]
        )
