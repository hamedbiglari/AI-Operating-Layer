"""Regression tests for POST /api/v1/queries/classify."""

import json

from fastapi.testclient import TestClient

import app.api.v1.queries as queries_api


def _import_rows(client: TestClient, headers: dict, rows: list[dict]):
    return client.post(
        "/api/v1/queries/import",
        data={"source": "manual", "rows_json": json.dumps(rows)},
        headers=headers,
    )


def test_classify_pending_queries_counts_only_queries_with_new_intents(
    client: TestClient,
    register_org,
    monkeypatch,
) -> None:
    org = register_org()
    headers = org["headers"]

    imported = _import_rows(
        client,
        headers,
        [
            {"query": "pending classification query one"},
            {"query": "pending classification query two"},
        ],
    )
    assert imported.status_code == 201, imported.text
    assert imported.json()["created_count"] == 2

    calls = []
    outcomes = [[object()], []]

    def fake_classify(db, *, query, actor_user_id):
        calls.append((db, query, actor_user_id))
        return outcomes[len(calls) - 1]

    monkeypatch.setattr(
        queries_api.intent_service,
        "classify_query",
        fake_classify,
    )

    response = client.post("/api/v1/queries/classify", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json() == {"scanned": 2, "classified": 1}
    assert len(calls) == 2
    assert all(call[0] is not None for call in calls)
    assert len({call[2] for call in calls}) == 1
