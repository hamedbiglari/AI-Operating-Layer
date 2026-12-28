"""Regression coverage for evidence-dimension directness and verification branches."""
import uuid

from sqlalchemy import text

from tests.test_knowledge_schema import _category, _topic

K = "/api/v1/knowledge"


def _create_claim(client, org, ko, section_key="composition"):
    entity = client.post(
        "/api/v1/entities",
        headers=org["headers"],
        json={
            "knowledge_object_id": ko["id"],
            "entity_type": "ingredient",
            "canonical_name": f"E{uuid.uuid4().hex[:8]}",
        },
    )
    assert entity.status_code in (200, 201), entity.text

    claim = client.post(
        "/api/v1/claims",
        headers=org["headers"],
        json={
            "knowledge_object_id": ko["id"],
            "subject_entity_id": entity.json()["id"],
            "predicate": "contains",
            "object_value": "mannitol",
            "claim_type": "composition",
            "section_key": section_key,
        },
    )
    assert claim.status_code in (200, 201), claim.text
    return claim.json()


def _add_evidence(client, org, claim, db_session, *, directness, verified):
    source = client.post(
        "/api/v1/sources",
        headers=org["headers"],
        json={
            "title": f"Study {uuid.uuid4().hex[:8]}",
            "source_type": "scientific_paper",
        },
    )
    assert source.status_code in (200, 201), source.text

    evidence = client.post(
        "/api/v1/evidence",
        headers=org["headers"],
        json={
            "source_id": source.json()["id"],
            "summary": "Evidence finding",
            "directness": directness,
            "evidence_strength": "moderate",
        },
    )
    assert evidence.status_code in (200, 201), evidence.text
    evidence_id = evidence.json()["id"]

    if verified:
        db_session.execute(
            text("UPDATE evidence SET status = 'verified' WHERE id = :evidence_id"),
            {"evidence_id": evidence_id},
        )
        db_session.flush()
        db_session.expire_all()

    link = client.post(
        "/api/v1/claim-evidence",
        headers=org["headers"],
        json={
            "claim_id": claim["id"],
            "evidence_id": evidence_id,
            "relation": "supports",
        },
    )
    assert link.status_code in (200, 201), link.text
    return evidence_id


def test_verified_indirect_evidence_increments_indirect_not_direct(
    client, register_org, db_session
):
    org = register_org()
    category = _category(client, org)
    topic = _topic(client, org, "Taranjabin", category["id"])
    claim = _create_claim(client, org, topic)

    _add_evidence(
        client,
        org,
        claim,
        db_session,
        directness="indirect",
        verified=True,
    )

    response = client.post(
        f"{K}/{topic['id']}/coverage/run", headers=org["headers"]
    )
    assert response.status_code == 201, response.text

    evidence_dimension = response.json()["dimensions"]["evidence"]
    assert evidence_dimension["evidence_rows"] == 1
    assert evidence_dimension["verified_evidence"] == 1
    assert evidence_dimension["direct"] == 0
    assert evidence_dimension["indirect"] == 1
    assert evidence_dimension["supported_claims"] == 1
    assert evidence_dimension["percent_supported"] == 100.0


def test_mixed_verified_direct_indirect_and_unverified_evidence_are_counted_separately(
    client, register_org, db_session
):
    org = register_org()
    category = _category(client, org)
    topic = _topic(client, org, "Taranjabin", category["id"])
    claim = _create_claim(client, org, topic)

    _add_evidence(
        client,
        org,
        claim,
        db_session,
        directness="direct",
        verified=True,
    )
    _add_evidence(
        client,
        org,
        claim,
        db_session,
        directness="indirect",
        verified=True,
    )
    _add_evidence(
        client,
        org,
        claim,
        db_session,
        directness="direct",
        verified=False,
    )

    response = client.post(
        f"{K}/{topic['id']}/coverage/run", headers=org["headers"]
    )
    assert response.status_code == 201, response.text

    evidence_dimension = response.json()["dimensions"]["evidence"]
    assert evidence_dimension["evidence_rows"] == 3
    assert evidence_dimension["verified_evidence"] == 2
    assert evidence_dimension["direct"] == 1
    assert evidence_dimension["indirect"] == 1
    assert evidence_dimension["supported_claims"] == 1


def test_unverified_evidence_does_not_increment_verified_direct_or_indirect_counts(
    client, register_org, db_session
):
    org = register_org()
    category = _category(client, org)
    topic = _topic(client, org, "Taranjabin", category["id"])
    claim = _create_claim(client, org, topic)

    _add_evidence(
        client,
        org,
        claim,
        db_session,
        directness="direct",
        verified=False,
    )

    response = client.post(
        f"{K}/{topic['id']}/coverage/run", headers=org["headers"]
    )
    assert response.status_code == 201, response.text

    evidence_dimension = response.json()["dimensions"]["evidence"]
    assert evidence_dimension["evidence_rows"] == 1
    assert evidence_dimension["verified_evidence"] == 0
    assert evidence_dimension["direct"] == 0
    assert evidence_dimension["indirect"] == 0
    assert evidence_dimension["supported_claims"] == 1
