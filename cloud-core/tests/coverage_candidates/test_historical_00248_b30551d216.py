"""
Regression tests for updating ClaimEvidence links, including explicit
weight/notes updates, omitted-field preservation, and explicit null clearing.
"""

from fastapi.testclient import TestClient


def _setup_claim(client: TestClient, headers: dict) -> dict:
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    subject = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
        },
        headers=headers,
    ).json()
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ko["id"],
            "subject_entity_id": subject["id"],
            "predicate": "has_taste",
            "object_value": "sweet",
        },
        headers=headers,
    ).json()
    return claim


def _create_evidence(client: TestClient, headers: dict) -> dict:
    source = client.post(
        "/api/v1/sources",
        json={"source_type": "scientific_paper", "title": "Source"},
        headers=headers,
    ).json()
    evidence = client.post(
        "/api/v1/evidence",
        json={
            "source_id": source["id"],
            "evidence_strength": "very_low",
            "summary": "A finding.",
        },
        headers=headers,
    ).json()
    return evidence


def _create_link(
    client: TestClient,
    headers: dict,
    claim_id: str,
    evidence_id: str,
    relation: str = "supports",
) -> dict:
    response = client.post(
        "/api/v1/claim-evidence",
        json={
            "claim_id": claim_id,
            "evidence_id": evidence_id,
            "relation": relation,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_update_link_applies_explicit_relation_weight_and_notes(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _setup_claim(client, headers)
    evidence = _create_evidence(client, headers)
    link = _create_link(client, headers, claim["id"], evidence["id"])

    response = client.patch(
        f"/api/v1/claim-evidence/{link['id']}",
        json={
            "relation": "contradicts",
            "weight": 0.75,
            "notes": "Updated evidence note.",
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["relation"] == "contradicts"
    assert updated["weight"] == 0.75
    assert updated["notes"] == "Updated evidence note."


def test_update_link_preserves_omitted_fields_and_clears_explicit_nulls(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _setup_claim(client, headers)
    evidence = _create_evidence(client, headers)
    link = _create_link(client, headers, claim["id"], evidence["id"])

    initial_update = client.patch(
        f"/api/v1/claim-evidence/{link['id']}",
        json={"weight": 0.4, "notes": "Original note."},
        headers=headers,
    )
    assert initial_update.status_code == 200, initial_update.text

    relation_only_update = client.patch(
        f"/api/v1/claim-evidence/{link['id']}",
        json={"relation": "contradicts"},
        headers=headers,
    )
    assert relation_only_update.status_code == 200, relation_only_update.text
    relation_only = relation_only_update.json()
    assert relation_only["relation"] == "contradicts"
    assert relation_only["weight"] == 0.4
    assert relation_only["notes"] == "Original note."

    clear_update = client.patch(
        f"/api/v1/claim-evidence/{link['id']}",
        json={"weight": None, "notes": None},
        headers=headers,
    )
    assert clear_update.status_code == 200, clear_update.text
    cleared = clear_update.json()
    assert cleared["relation"] == "contradicts"
    assert cleared["weight"] is None
    assert cleared["notes"] is None
