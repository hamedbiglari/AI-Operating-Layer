"""
Regression tests for relationship listing object_id filtering.
"""

from uuid import uuid4

from fastapi.testclient import TestClient


def _setup_two_entities(client: TestClient, headers: dict) -> dict:
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    e1 = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Taranjabin"},
        headers=headers,
    ).json()
    e2 = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "compound", "canonical_name": "Mannitol"},
        headers=headers,
    ).json()
    return {"ko": ko, "e1": e1, "e2": e2}


def _create_entity(client: TestClient, headers: dict, knowledge_object_id: str, name: str) -> dict:
    response = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": knowledge_object_id,
            "entity_type": "compound",
            "canonical_name": name,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_relationship(
    client: TestClient,
    headers: dict,
    *,
    subject_id: str,
    object_id: str,
) -> dict:
    response = client.post(
        "/api/v1/relationships",
        headers=headers,
        json={
            "subject_type": "entity",
            "subject_id": subject_id,
            "object_type": "entity",
            "object_id": object_id,
            "predicate": "related_to",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_list_relationships_filters_by_object_id(client: TestClient, register_org) -> None:
    org = register_org()
    headers = org["headers"]
    ctx = _setup_two_entities(client, headers)
    e3 = _create_entity(client, headers, ctx["ko"]["id"], "Sorbitol")

    rel_to_e2 = _create_relationship(
        client,
        headers,
        subject_id=ctx["e1"]["id"],
        object_id=ctx["e2"]["id"],
    )
    rel_to_e3 = _create_relationship(
        client,
        headers,
        subject_id=ctx["e1"]["id"],
        object_id=e3["id"],
    )

    filtered_e2 = client.get(
        "/api/v1/relationships",
        headers=headers,
        params={"object_id": ctx["e2"]["id"]},
    )
    assert filtered_e2.status_code == 200, filtered_e2.text
    payload_e2 = filtered_e2.json()
    assert payload_e2["total"] == 1
    assert [item["id"] for item in payload_e2["items"]] == [rel_to_e2["id"]]
    assert payload_e2["items"][0]["object_id"] == ctx["e2"]["id"]

    filtered_e3 = client.get(
        "/api/v1/relationships",
        headers=headers,
        params={"object_id": e3["id"]},
    )
    assert filtered_e3.status_code == 200, filtered_e3.text
    payload_e3 = filtered_e3.json()
    assert payload_e3["total"] == 1
    assert [item["id"] for item in payload_e3["items"]] == [rel_to_e3["id"]]
    assert payload_e3["items"][0]["object_id"] == e3["id"]

    missing = client.get(
        "/api/v1/relationships",
        headers=headers,
        params={"object_id": str(uuid4())},
    )
    assert missing.status_code == 200, missing.text
    assert missing.json()["total"] == 0
    assert missing.json()["items"] == []
