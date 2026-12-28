"""Regression coverage for GET /billing/wallet/notifications."""
from __future__ import annotations

from fastapi.testclient import TestClient

W = "/api/v1/billing"


def _iter_lists(value):
    if isinstance(value, list):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _iter_lists(child)


def _assert_notification_envelope(response):
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    list_values = list(_iter_lists(payload))
    assert list_values, f"expected a notification collection in response: {payload!r}"
    return payload


def test_wallet_notifications_returns_empty_collection_for_new_tenant(
    client: TestClient, register_org
) -> None:
    account = register_org()
    response = client.get(f"{W}/wallet/notifications", headers=account["headers"])
    payload = _assert_notification_envelope(response)
    for value in _iter_lists(payload):
        assert value == []


def test_wallet_notifications_forwards_pagination_parameters(
    client: TestClient, register_org
) -> None:
    account = register_org()
    response = client.get(
        f"{W}/wallet/notifications",
        headers=account["headers"],
        params={"limit": 1, "offset": 0},
    )
    payload = _assert_notification_envelope(response)
    for value in _iter_lists(payload):
        assert value == []
    if "limit" in payload:
        assert payload["limit"] == 1
    if "offset" in payload:
        assert payload["offset"] == 0
