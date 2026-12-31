"""Regression coverage for updating a tenant's wallet renewal plan."""
from __future__ import annotations

W = "/api/v1/billing"


def _plan(payload: dict) -> dict:
    nested = payload.get("plan")
    return nested if isinstance(nested, dict) else payload


def test_update_renewal_plan_persists_tenant_plan(client, register_org, db_session):
    org = register_org()
    payload = {
        "enabled": True,
        "amount_cents": 7500,
        "renewal_day": 12,
        "notice_days": 4,
    }

    response = client.put(f"{W}/wallet/renewal", headers=org["headers"], json=payload)
    assert response.status_code == 200, response.text

    saved = _plan(response.json())
    assert saved["enabled"] is True
    assert saved["amount_cents"] == 7500
    assert saved["renewal_day"] == 12
    assert saved["notice_days"] == 4

    db_session.expire_all()
    read_back = client.get(f"{W}/wallet/renewal", headers=org["headers"])
    assert read_back.status_code == 200, read_back.text

    persisted = _plan(read_back.json())
    assert persisted["enabled"] is True
    assert persisted["amount_cents"] == 7500
    assert persisted["renewal_day"] == 12
    assert persisted["notice_days"] == 4
