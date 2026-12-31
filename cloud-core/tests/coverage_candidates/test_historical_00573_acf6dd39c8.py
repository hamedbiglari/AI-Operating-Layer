"""Regression tests for ClaimEvidence listing filters."""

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
    *,
    summary: str,
    strength: str = "high",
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
    *,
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


def test_list_claim_evidence_links_filters_by_evidence_id(
    client: TestClient,
    register_org,
) -> None:
    org = register_org()
    headers = org["headers"]

    claim = _setup_claim(client, headers)
    first_evidence = _create_evidence(
        client,
        headers,
        summary="First finding.",
    )
    second_evidence = _create_evidence(
        client,
        headers,
        summary="Second finding.",
    )

    first_link = _link_evidence(
        client,
        headers,
        claim_id=claim["id"],
        evidence_id=first_evidence["id"],
    )
    second_link = _link_evidence(
        client,
        headers,
        claim_id=claim["id"],
        evidence_id=second_evidence["id"],
    )

    response = client.get(
        "/api/v1/claim-evidence",
        params={"evidence_id": second_evidence["id"]},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1

    returned = body["items"][0]
    assert returned["id"] == second_link["id"]
    assert returned["claim_id"] == claim["id"]
    assert returned["evidence_id"] == second_evidence["id"]
    assert returned["id"] != first_link["id"]
