"""Regression coverage for KnowledgeObject JSON representation absence handling."""

from uuid import uuid4

from fastapi.testclient import TestClient


def test_json_representation_returns_not_found_for_missing_object(
    client: TestClient, register_org
) -> None:
    org = register_org()
    missing_id = uuid4()

    response = client.get(
        f"/api/v1/knowledge/{missing_id}/representation",
        headers=org["headers"],
    )

    assert response.status_code == 404
    assert "canonical_name" not in response.json()


def test_json_representation_does_not_leak_another_tenants_object(
    client: TestClient, register_org
) -> None:
    owner = register_org()
    other_org = register_org()

    created = client.post(
        "/api/v1/knowledge",
        json={
            "canonical_name": "Private Tenant Object",
            "object_type": "plant",
            "description": "Must remain owner-private.",
        },
        headers=owner["headers"],
    )
    assert created.status_code in (200, 201)
    object_id = created.json()["id"]

    response = client.get(
        f"/api/v1/knowledge/{object_id}/representation",
        headers=other_org["headers"],
    )

    assert response.status_code == 404
    assert "Private Tenant Object" not in response.text
