"""Regression tests for app.services.claim_service.update_claim."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.models.enums import ClaimStatus
from app.services import knowledge_graph_version_service as graph_versions
from app.services.claim_service import InvalidClaimObjectError, update_claim


def _create_claim(client: TestClient, headers: dict) -> dict:
    knowledge_object = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    )
    assert knowledge_object.status_code == 201, knowledge_object.text

    subject = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": knowledge_object.json()["id"],
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
        },
        headers=headers,
    )
    assert subject.status_code == 201, subject.text

    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": knowledge_object.json()["id"],
            "subject_entity_id": subject.json()["id"],
            "predicate": "has_taste",
            "object_value": "sweet",
        },
        headers=headers,
    )
    assert claim.status_code == 201, claim.text
    return claim.json()


def test_update_claim_persists_claim_type_and_confidence(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _create_claim(client, headers)

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"claim_type": "causal", "confidence": 0.72},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["claim_type"] == "causal"
    assert updated["confidence"] == 0.72
    assert updated["predicate"] == "has_taste"
    assert updated["object_value"] == "sweet"
    assert updated["object_entity_id"] is None

    persisted = client.get(f"/api/v1/claims/{claim['id']}", headers=headers)
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()["claim_type"] == "causal"
    assert persisted.json()["confidence"] == 0.72


def test_update_claim_rejects_clearing_both_object_representations(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _create_claim(client, headers)

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"object_entity_id": None, "object_value": None},
        headers=headers,
    )

    assert response.status_code in {400, 422}, response.text
    assert "Cannot clear both object_entity_id and object_value" in response.text

    persisted = client.get(f"/api/v1/claims/{claim['id']}", headers=headers)
    assert persisted.status_code == 200, persisted.text
    body = persisted.json()
    assert body["object_entity_id"] is None
    assert body["object_value"] == "sweet"


def test_update_claim_rejects_invalid_persisted_object_invariant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        predicate="has_taste",
        status=ClaimStatus.DRAFT,
        object_entity_id=None,
        object_value=None,
    )

    monkeypatch.setattr(graph_versions, "snapshot_claim", lambda value: {})
    monkeypatch.setattr(
        graph_versions,
        "claim_relationship_snapshots",
        lambda *args, **kwargs: {},
    )

    with pytest.raises(
        InvalidClaimObjectError,
        match="zero or two object representations",
    ):
        update_claim(
            None,
            claim=claim,
            predicate=None,
            object_entity_id_provided=False,
            object_entity_id=None,
            object_value_provided=False,
            object_value=None,
            claim_type=None,
            confidence=None,
            actor_user_id=uuid4(),
        )

    assert claim.object_entity_id is None
    assert claim.object_value is None
