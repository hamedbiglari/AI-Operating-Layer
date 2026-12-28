"""Regression tests for query_service.update_query commercial_value updates."""

import json

from fastapi.testclient import TestClient


def _import_query(client: TestClient, headers: dict, text: str) -> dict:
    response = client.post(
        "/api/v1/queries/import",
        data={"source": "manual", "rows_json": json.dumps([{"query": text}])},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["items"][0]


def _find_query(client: TestClient, headers: dict, query_id: str) -> dict:
    response = client.get("/api/v1/queries", headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    matches = [item for item in items if item["id"] == query_id]
    assert len(matches) == 1
    return matches[0]


def test_update_query_sets_commercial_value_without_touching_other_fields(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    imported = _import_query(client, headers, "قیمت ترنجبین اصل")
    query_id = imported["query_id"]

    before = _find_query(client, headers, query_id)
    original_search_volume = before["search_volume"]
    original_priority = before["priority"]

    response = client.patch(
        f"/api/v1/queries/{query_id}",
        json={"commercial_value": 0.0},
        headers=headers,
    )
    assert response.status_code == 200, response.text

    after = _find_query(client, headers, query_id)
    assert after["commercial_value"] == 0.0
    assert after["search_volume"] == original_search_volume
    assert after["priority"] == original_priority
