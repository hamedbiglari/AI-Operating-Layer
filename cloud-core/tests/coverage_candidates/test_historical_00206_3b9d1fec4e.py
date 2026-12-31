"""Regression tests for recompute_claim_aggregate MIXED and NEUTRAL branches."""

from fastapi.testclient import TestClient


def _setup_claim(client: TestClient, headers: dict) -> dict:
    ko_response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    )
    assert ko_response.status_code == 201, ko_response.text
    ko = ko_response.json()

    subject_response = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
        },
        headers=headers,
    )
    assert subject_response.status_code == 201, subject_response.text
    subject = subject_response.json()

    claim_response = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ko["id"],
            "subject_entity_id": subject["id"],
            "predicate": "has_taste",
            "object_value": "sweet",
        },
        headers=headers,
    )
    assert claim_response.status_code == 201, claim_response.text
    return claim_response.json()


def _create_evidence(
    client: TestClient,
    headers: dict,
    strength: str = "high",
    summary: str = "A finding.",
) -> dict:
    source_response = client.post(
        "/api/v1/sources",
        json={"source_type": "scientific_paper", "title": "Source"},
        headers=headers,
    )
    assert source_response.status_code == 201, source_response.text
    source = source_response.json()

    evidence_response = client.post(
        "/api/v1/evidence",
        json={
            "source_id": source["id"],
            "evidence_strength": strength,
            "summary": summary,
        },
        headers=headers,
    )
    assert evidence_response.status_code == 201, evidence_response.text
    return evidence_response.json()


def _link_evidence(
    client: TestClient,
    headers: dict,
    claim_id: str,
    evidence_id: str,
    relation: str,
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


def _verify_evidence(client: TestClient, headers: dict, evidence_id: str) -> dict:
    response = client.post(
        f"/api/v1/evidence/{evidence_id}/review",
        json={"status": "verified"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _get_claim(client: TestClient, headers: dict, claim_id: str) -> dict:
    response = client.get(f"/api/v1/claims/{claim_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_verified_mixed_evidence_splits_weight_and_yields_conflict(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _setup_claim(client, headers)
    evidence = _create_evidence(client, headers, strength="high", summary="Mixed finding.")

    _link_evidence(client, headers, claim["id"], evidence["id"], relation="mixed")
    _verify_evidence(client, headers, evidence["id"])

    refreshed = _get_claim(client, headers, claim["id"])
    assert refreshed["evidence_strength"] == "conflicting"


def test_two_verified_mixed_evidence_rows_contribute_to_both_conflict_sides(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _setup_claim(client, headers)

    for index in range(2):
        evidence = _create_evidence(
            client,
            headers,
            strength="high",
            summary=f"Mixed finding {index}.",
        )
        _link_evidence(client, headers, claim["id"], evidence["id"], relation="mixed")
        _verify_evidence(client, headers, evidence["id"])

    refreshed = _get_claim(client, headers, claim["id"])
    assert refreshed["evidence_strength"] == "conflicting"


def test_verified_neutral_evidence_contributes_to_neither_side(
    client: TestClient, register_org
) -> None:
    org = register_org()
    headers = org["headers"]
    claim = _setup_claim(client, headers)

    for index in range(2):
        evidence = _create_evidence(
            client,
            headers,
            strength="high",
            summary=f"Neutral finding {index}.",
        )
        _link_evidence(client, headers, claim["id"], evidence["id"], relation="neutral")
        _verify_evidence(client, headers, evidence["id"])

    refreshed = _get_claim(client, headers, claim["id"])
    assert refreshed["evidence_strength"] == "insufficient"
