import logging
import uuid

from fastapi.testclient import TestClient

from app.api.v1 import visibility


def _create_project(client: TestClient, headers: dict) -> dict:
    response = client.post(
        "/api/v1/visibility/projects",
        json={
            "name": f"proj-{uuid.uuid4().hex[:8]}",
            "markets": ["US"],
            "languages": ["en"],
            "platforms": ["chatgpt"],
            "target_brand": "Taranjabin Co",
            "target_domain": "merchant.example",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_run_returns_accepted_and_logs_warning_when_enqueue_fails(
    client: TestClient,
    register_org,
    monkeypatch,
    caplog,
) -> None:
    org = register_org()
    headers = org["headers"]
    project = _create_project(client, headers)

    budget_response = client.put(
        "/api/v1/visibility/budget",
        json={"period_limit": 5.0, "currency": "USD"},
        headers=headers,
    )
    assert budget_response.status_code == 200, budget_response.text

    enqueue_calls = []

    class FailingEnqueueTask:
        def delay(self, *args, **kwargs):
            enqueue_calls.append((args, kwargs))
            raise RuntimeError("broker unavailable")

    monkeypatch.setattr(visibility, "execute_visibility_run", FailingEnqueueTask())

    with caplog.at_level(logging.WARNING):
        response = client.post(
            f"/api/v1/visibility/projects/{project['id']}/runs",
            json={"platform": "chatgpt", "provider_name": "fixture"},
            headers=headers,
        )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued"
    assert body["run_id"]
    assert body["status_url"] == f"/api/v1/visibility/runs/{body['run_id']}"

    assert len(enqueue_calls) == 1
    args, kwargs = enqueue_calls[0]
    assert args[0] == body["run_id"]
    assert kwargs == {}

    warning_messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    assert any(
        "visibility run enqueue failed" in message and body["run_id"] in message
        for message in warning_messages
    ), warning_messages

    persisted = client.get(
        f"/api/v1/visibility/runs/{body['run_id']}",
        headers=headers,
    )
    assert persisted.status_code == 200, persisted.text
    persisted_body = persisted.json()
    assert persisted_body["id"] == body["run_id"]
    assert persisted_body["status"] == "queued"
