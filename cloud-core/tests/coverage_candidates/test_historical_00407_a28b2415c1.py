"""Regression tests for relationship confidence updates."""

import pytest
from fastapi.testclient import TestClient


def _setup_two_entities(client: TestClient, headers: dict) -> dict:
    knowledge_object = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    first = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": knowledge_object["id"],
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
        },
        headers=headers,
    ).json()
    second = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": knowledge_object["id"],
            "entity_type": "compound",
            "canonical_name": "Mannitol",
        },
        headers=headers,
    ).json()
    return {"knowledge_object": knowledge_object, "first": first, "second": second}


def _create_relationship(client: TestClient, headers: dict) -> dict:
    context = _setup_two_entities(client, headers)
    response = client.post(
        "/api/v1/relationships",
        headers=headers,
        json={
            "subject_type": "entity",
            "subject_id": context["first"]["id"],
            "object_type": "entity",
            "object_id": context["second"]["id"],
            "predicate": "related_to",
            "confidence": 0.25,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_update_relationship_persists_zero_confidence_without_changing_status(
    client: TestClient, register_org
) -> None:
    organization = register_org()
    headers = organization["headers"]
    created = _create_relationship(client, headers)

    assert created["confidence"] == pytest.approx(0.25)
    original_status = created["status"]

    response = client.patch(
        f"/api/v1/relationships/{created['id']}",
        headers=headers,
        json={"confidence": 0.0},
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["id"] == created["id"]
    assert updated["confidence"] == pytest.approx(0.0)
    assert updated["status"] == original_status

    listed = client.get("/api/v1/relationships", headers=headers)
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    assert payload["total"] >= 1
    persisted = next(item for item in payload["items"] if item["id"] == created["id"])
    assert persisted["confidence"] == pytest.approx(0.0)
    assert persisted["status"] == original_status
