"""Regression tests for relationship predicate validation in create_relationship."""

import pytest
from fastapi.testclient import TestClient


def _setup_two_entities(client: TestClient, headers: dict) -> dict:
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    e1 = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
        },
        headers=headers,
    ).json()
    e2 = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "compound",
            "canonical_name": "Mannitol",
        },
        headers=headers,
    ).json()
    return {"ko": ko, "e1": e1, "e2": e2}


@pytest.mark.parametrize(
    ("predicate", "expected_error"),
    [
        ("model_invented_relation", "is not registered"),
        ("causes", "Causal relationships are disabled"),
    ],
)
def test_create_relationship_rejects_invalid_predicate_without_persisting(
    client: TestClient,
    register_org,
    predicate: str,
    expected_error: str,
) -> None:
    org = register_org()
    ctx = _setup_two_entities(client, org["headers"])

    response = client.post(
        "/api/v1/relationships",
        headers=org["headers"],
        json={
            "subject_type": "entity",
            "subject_id": ctx["e1"]["id"],
            "predicate": predicate,
            "object_type": "entity",
            "object_id": ctx["e2"]["id"],
        },
    )

    assert response.status_code == 422, response.text
    assert expected_error in response.text

    listed = client.get("/api/v1/relationships", headers=org["headers"])
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 0
