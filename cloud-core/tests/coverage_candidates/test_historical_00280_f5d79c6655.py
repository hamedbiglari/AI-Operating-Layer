"""Regression coverage for wallet ledger export filtering and validation."""
from __future__ import annotations

from uuid import UUID, uuid4

from app.services import billing_service

EXPORT_URL = "/api/v1/billing/wallet/ledger/export.json"


def test_export_ledger_rejects_unknown_entry_type(client, register_org):
    account = register_org()

    response = client.get(
        EXPORT_URL,
        headers=account["headers"],
        params={"entry_type": "unsupported-ledger-type"},
    )

    assert response.status_code == 422
    assert "Unsupported wallet-ledger entry type." in response.text


def test_export_ledger_filters_by_entry_type(client, funded_register_org, db_session):
    account = funded_register_org()
    organization_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])

    reservation = billing_service.reserve(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        amount_cents=500,
        reference="ledger-export-filter",
        idempotency_key=f"ledger-export-{uuid4().hex}",
    )
    billing_service.settle(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        reservation_id=reservation.id,
        actual_cents=100,
    )
    db_session.commit()

    unfiltered_response = client.get(
        EXPORT_URL,
        headers=account["headers"],
        params={"limit": 100},
    )
    assert unfiltered_response.status_code == 200
    unfiltered = unfiltered_response.json()
    entries = unfiltered["entries"]
    assert entries

    entry_types = {entry["entry_type"] for entry in entries}
    assert len(entry_types) >= 2
    selected_type = sorted(entry_types)[0]
    expected_entries = [
        entry for entry in entries if entry["entry_type"] == selected_type
    ]
    assert expected_entries
    assert any(entry["entry_type"] != selected_type for entry in entries)

    filtered_response = client.get(
        EXPORT_URL,
        headers=account["headers"],
        params={"entry_type": selected_type, "limit": 100},
    )
    assert filtered_response.status_code == 200
    filtered = filtered_response.json()

    assert filtered["schema_version"] == 1
    assert filtered["organization_id"] == str(organization_id)
    assert filtered["total"] == len(expected_entries)
    assert filtered["entries"] == expected_entries
    assert all(
        entry["entry_type"] == selected_type for entry in filtered["entries"]
    )
    assert filtered_response.headers["content-disposition"] == (
        'attachment; filename="wallet-ledger-0.json"'
    )
    assert filtered_response.headers["cache-control"] == "no-store"
