"""
Integration tests for Claims: creation, the object_entity_id/object_value
validation rule, and the review lifecycle.
"""

from fastapi.testclient import TestClient


def _setup_ko_with_entities(client: TestClient, headers: dict) -> dict:
    ko = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    subject = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Taranjabin"},
        headers=headers,
    ).json()
    obj = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko["id"], "entity_type": "compound", "canonical_name": "Mannitol"},
        headers=headers,
    ).json()
    return {"ko": ko, "subject": subject, "object": obj}


def test_create_claim_with_object_entity(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])

    response = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
            "confidence": 0.9,
            # Public callers cannot choose the provenance of a graph edge.
            "source_generated": True,
            "relationship_origin": "inferred",
        },
        headers=org["headers"],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["predicate"] == "contains"
    assert body["status"] == "draft"
    assert body["evidence_strength"] == "unverified"
    assert body["human_reviewed"] is False
    assert body["source_generated"] is False
    assert body["relationship_origin"] == "user_asserted"
    projected = client.get(
        "/api/v1/relationships", params={"source_claim_id": body["id"]}, headers=org["headers"]
    )
    assert projected.status_code == 200, projected.text
    assert projected.json()["total"] == 1
    relationship = projected.json()["items"][0]
    assert relationship["source_claim_id"] == body["id"]
    assert relationship["origin"] == "user_asserted"
    assert relationship["validation_status"] == "candidate"


def test_create_claim_with_object_value_literal(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])

    response = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "has_taste",
            "object_value": "sweet",
        },
        headers=org["headers"],
    )
    assert response.status_code == 201
    assert response.json()["object_value"] == "sweet"
    projected = client.get(
        "/api/v1/relationships", params={"source_claim_id": response.json()["id"]}, headers=org["headers"]
    )
    assert projected.status_code == 200
    assert projected.json()["total"] == 0


def test_duplicate_entity_claims_keep_separate_lineage_and_require_reconciliation(
    client: TestClient, register_org,
) -> None:
    org = register_org()
    other = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    payload = {
        "knowledge_object_id": ctx["ko"]["id"],
        "subject_entity_id": ctx["subject"]["id"],
        "predicate": "contains",
        "object_entity_id": ctx["object"]["id"],
    }
    first = client.post("/api/v1/claims", json=payload, headers=org["headers"])
    second = client.post("/api/v1/claims", json=payload, headers=org["headers"])
    assert first.status_code == second.status_code == 201

    first_edge = client.get(
        "/api/v1/relationships", params={"source_claim_id": first.json()["id"]}, headers=org["headers"]
    ).json()["items"][0]
    second_edge = client.get(
        "/api/v1/relationships", params={"source_claim_id": second.json()["id"]}, headers=org["headers"]
    ).json()["items"][0]
    assert first_edge["id"] != second_edge["id"]
    assert first_edge["validation_status"] == "candidate"
    assert second_edge["validation_status"] == "reconciliation_required"
    foreign_lookup = client.get(
        "/api/v1/relationships", params={"source_claim_id": first.json()["id"]}, headers=other["headers"]
    )
    assert foreign_lookup.status_code == 200
    assert foreign_lookup.json()["total"] == 0


def test_claim_projection_retires_and_reactivates_when_object_representation_changes(
    client: TestClient, register_org,
) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post("/api/v1/claims", headers=org["headers"], json={
        "knowledge_object_id": ctx["ko"]["id"],
        "subject_entity_id": ctx["subject"]["id"],
        "predicate": "contains",
        "object_entity_id": ctx["object"]["id"],
    })
    assert claim.status_code == 201, claim.text
    claim_id = claim.json()["id"]
    edge = client.get(
        "/api/v1/relationships", params={"source_claim_id": claim_id}, headers=org["headers"]
    ).json()["items"][0]

    literal = client.patch(f"/api/v1/claims/{claim_id}", headers=org["headers"], json={
        "object_entity_id": None, "object_value": "present as a literal",
    })
    assert literal.status_code == 200, literal.text
    retired = client.get(f"/api/v1/relationships/{edge['id']}", headers=org["headers"]).json()
    assert retired["status"] == "deprecated"
    assert retired["validation_status"] == "superseded"

    restored = client.patch(f"/api/v1/claims/{claim_id}", headers=org["headers"], json={
        "object_entity_id": ctx["object"]["id"], "object_value": None,
    })
    assert restored.status_code == 200, restored.text
    current = client.get(f"/api/v1/relationships/{edge['id']}", headers=org["headers"]).json()
    assert current["status"] == "active"
    assert current["validation_status"] == "candidate"
    assert current["object_id"] == ctx["object"]["id"]


def test_claim_projection_validation_uses_approved_claim_evidence_and_reopens_on_link_change(
    client: TestClient, register_org,
) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post("/api/v1/claims", headers=org["headers"], json={
        "knowledge_object_id": ctx["ko"]["id"],
        "subject_entity_id": ctx["subject"]["id"],
        "predicate": "contains",
        "object_entity_id": ctx["object"]["id"],
    }).json()
    edge = client.get(
        "/api/v1/relationships", params={"source_claim_id": claim["id"]}, headers=org["headers"]
    ).json()["items"][0]
    source = client.post("/api/v1/sources", headers=org["headers"], json={
        "source_type": "scientific_paper", "title": "Claim projection source",
    }).json()
    evidence = client.post("/api/v1/evidence", headers=org["headers"], json={
        "source_id": source["id"], "summary": "Evidence for the Claim-derived relationship",
    }).json()
    claim_link = client.post("/api/v1/claim-evidence", headers=org["headers"], json={
        "claim_id": claim["id"], "evidence_id": evidence["id"], "relation": "supports",
    })
    assert claim_link.status_code == 201, claim_link.text
    verified = client.post(f"/api/v1/evidence/{evidence['id']}/review", headers=org["headers"], json={
        "status": "verified", "note": "Source checked",
    })
    assert verified.status_code == 200, verified.text

    path_response = client.get("/api/v1/relationships/paths", headers=org["headers"], params={
        "source_type": "entity", "source_id": ctx["subject"]["id"],
        "target_type": "entity", "target_id": ctx["object"]["id"],
    })
    assert path_response.status_code == 200, path_response.text
    step = path_response.json()[0]["steps"][0]
    assert step["source_claim_id"] == claim["id"]
    assert step["evidence_count"] == step["supporting_count"] == 1
    summary = client.get("/api/v1/relationships/audit/summary", headers=org["headers"]).json()
    assert summary["relationships_with_evidence"] == 1
    assert summary["supporting_evidence_links"] == 1

    review_url = f"/api/v1/relationships/{edge['id']}/reviews"
    evidence_review = client.post(review_url, headers=org["headers"], json={
        "to_status": "evidence_review_required", "notes": "Claim evidence is available for review",
    })
    assert evidence_review.status_code == 201, evidence_review.text
    premature = client.post(review_url, headers=org["headers"], json={
        "to_status": "validated", "notes": "Evidence exists but Claim is still draft",
    })
    assert premature.status_code == 422
    assert "source Claim is approved and human-reviewed" in premature.text

    approved = client.post(f"/api/v1/claims/{claim['id']}/review", headers=org["headers"], json={
        "status": "approved", "note": "Claim reviewed",
    })
    assert approved.status_code == 200, approved.text
    validated = client.post(review_url, headers=org["headers"], json={
        "to_status": "validated", "notes": "Verified Claim evidence reviewed",
    })
    assert validated.status_code == 201, validated.text

    changed_link = client.patch(
        f"/api/v1/claim-evidence/{claim_link.json()['id']}", headers=org["headers"],
        json={"relation": "contradicts"},
    )
    assert changed_link.status_code == 200, changed_link.text
    current = client.get(f"/api/v1/relationships/{edge['id']}", headers=org["headers"]).json()
    assert current["validation_status"] == "evidence_review_required"


def test_claim_without_object_entity_or_value_is_rejected(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])

    response = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
        },
        headers=org["headers"],
    )
    assert response.status_code == 422


def test_claim_object_entity_from_another_knowledge_object_in_same_org_is_allowed(
    client: TestClient, register_org
) -> None:
    """Entities live under a Knowledge Object, but a Claim can reference
    any entity within the SAME organization regardless of which
    Knowledge Object it was created under (cross-referencing, e.g.
    "Taranjabin contains Mannitol" where Mannitol has its own KO)."""
    org = register_org()
    ko1 = client.post(
        "/api/v1/knowledge", json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=org["headers"],
    ).json()
    ko2 = client.post(
        "/api/v1/knowledge", json={"canonical_name": "Mannitol", "object_type": "compound"},
        headers=org["headers"],
    ).json()
    subject = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko1["id"], "entity_type": "plant", "canonical_name": "Taranjabin"},
        headers=org["headers"],
    ).json()
    obj = client.post(
        "/api/v1/entities",
        json={"knowledge_object_id": ko2["id"], "entity_type": "compound", "canonical_name": "Mannitol"},
        headers=org["headers"],
    ).json()

    response = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ko1["id"],
            "subject_entity_id": subject["id"],
            "predicate": "contains",
            "object_entity_id": obj["id"],
        },
        headers=org["headers"],
    )
    assert response.status_code == 201


def test_review_claim_marks_human_reviewed_and_sets_status(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()
    assert claim["human_reviewed"] is False

    response = client.post(
        f"/api/v1/claims/{claim['id']}/review",
        json={"status": "approved", "evidence_strength": "moderate", "note": "Looks solid"},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "approved"
    assert body["human_reviewed"] is True
    assert body["evidence_strength"] == "moderate"
    projected = client.get(
        "/api/v1/relationships", params={"source_claim_id": claim["id"]}, headers=org["headers"]
    ).json()["items"]
    assert len(projected) == 1
    assert projected[0]["validation_status"] == "evidence_review_required"


def test_review_with_non_review_status_is_rejected(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()

    response = client.post(
        f"/api/v1/claims/{claim['id']}/review",
        json={"status": "draft"},
        headers=org["headers"],
    )
    assert response.status_code == 422


def test_plain_update_cannot_change_status(client: TestClient, register_org) -> None:
    """Regression guard for the schema-level design decision: ClaimUpdate
    has no `status` field at all, so it's structurally impossible for a
    plain PATCH to bypass the review action."""
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"status": "approved", "predicate": "contains_updated"},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "draft"
    assert body["predicate"] == "contains_updated"


def test_list_claims_filtered_by_status(client: TestClient, register_org) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()
    client.post(
        f"/api/v1/claims/{claim['id']}/review",
        json={"status": "approved"},
        headers=org["headers"],
    )

    approved = client.get("/api/v1/claims?status=approved", headers=org["headers"]).json()
    assert any(c["id"] == claim["id"] for c in approved["items"])

    draft = client.get("/api/v1/claims?status=draft", headers=org["headers"]).json()
    assert all(c["id"] != claim["id"] for c in draft["items"])


def test_list_claims_filtered_by_evidence_strength(client: TestClient, register_org) -> None:
    """The Dashboard's "claims in conflict" count is the `total` of
    ?evidence_strength=conflicting, so the filter must be exact and tenant-scoped."""

    def make_claim(org: dict, ctx: dict, predicate: str) -> dict:
        return client.post(
            "/api/v1/claims",
            json={
                "knowledge_object_id": ctx["ko"]["id"],
                "subject_entity_id": ctx["subject"]["id"],
                "predicate": predicate,
                "object_entity_id": ctx["object"]["id"],
            },
            headers=org["headers"],
        ).json()

    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    conflicting = make_claim(org, ctx, "contains")
    strong = make_claim(org, ctx, "is_source_of")
    make_claim(org, ctx, "relates_to")  # left unverified
    client.post(
        f"/api/v1/claims/{conflicting['id']}/review",
        json={"status": "disputed", "evidence_strength": "conflicting"},
        headers=org["headers"],
    )
    client.post(
        f"/api/v1/claims/{strong['id']}/review",
        json={"status": "approved", "evidence_strength": "strong"},
        headers=org["headers"],
    )

    # Another organization's conflicting claim must never be counted.
    other = register_org()
    other_ctx = _setup_ko_with_entities(client, other["headers"])
    other_claim = make_claim(other, other_ctx, "contains")
    client.post(
        f"/api/v1/claims/{other_claim['id']}/review",
        json={"status": "disputed", "evidence_strength": "conflicting"},
        headers=other["headers"],
    )

    page = client.get("/api/v1/claims?evidence_strength=conflicting", headers=org["headers"]).json()
    assert [c["id"] for c in page["items"]] == [conflicting["id"]]
    assert page["total"] == 1

    strong_page = client.get("/api/v1/claims?evidence_strength=strong", headers=org["headers"]).json()
    assert [c["id"] for c in strong_page["items"]] == [strong["id"]]

    unfiltered = client.get("/api/v1/claims", headers=org["headers"]).json()
    assert unfiltered["total"] == 3

    bad = client.get("/api/v1/claims?evidence_strength=not_a_strength", headers=org["headers"])
    assert bad.status_code == 422


# --- Regression tests for the Phase 2 review's three MUST FIX findings -----


def test_create_claim_with_both_object_entity_and_value_is_rejected(
    client: TestClient, register_org
) -> None:
    """MUST FIX #1: the original CHECK constraint and Pydantic validator
    only required "at least one" of object_entity_id/object_value,
    which wrongly allowed BOTH to be set simultaneously. This must now
    be a true XOR, rejected at the API layer with a clean 422 (not a
    raw 500 from the database CHECK constraint)."""
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])

    response = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
            "object_value": "also this",
        },
        headers=org["headers"],
    )
    assert response.status_code == 422


def test_patch_can_switch_from_value_to_entity_in_one_call(
    client: TestClient, register_org
) -> None:
    """MUST FIX #2: switching representations must clear the other side
    automatically, without the client needing to explicitly null it out."""
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "has_taste",
            "object_value": "sweet",
        },
        headers=org["headers"],
    ).json()
    assert claim["object_value"] == "sweet"
    assert claim["object_entity_id"] is None

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"object_entity_id": ctx["object"]["id"]},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["object_entity_id"] == ctx["object"]["id"]
    assert body["object_value"] is None  # automatically cleared


def test_patch_can_switch_from_entity_to_value_in_one_call(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"object_value": "a literal now"},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["object_value"] == "a literal now"
    assert body["object_entity_id"] is None


def test_patch_sending_both_object_fields_non_null_is_rejected(
    client: TestClient, register_org
) -> None:
    """MUST FIX #2: sending both as non-null in the same PATCH must be
    rejected outright, not silently resolved in favor of one side."""
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_value": "sweet",
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"object_entity_id": ctx["object"]["id"], "object_value": "still sweet"},
        headers=org["headers"],
    )
    assert response.status_code == 422


def test_patch_clearing_object_entity_without_replacement_is_rejected(
    client: TestClient, register_org
) -> None:
    """MUST FIX #2: explicitly nulling object_entity_id with no
    object_value provided (and none already set) must be rejected —
    it would otherwise leave the claim with neither representation."""
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"object_entity_id": None},
        headers=org["headers"],
    )
    assert response.status_code == 422


def test_patch_clearing_object_value_without_replacement_is_rejected(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "has_taste",
            "object_value": "sweet",
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"object_value": None},
        headers=org["headers"],
    )
    assert response.status_code == 422


def test_patch_omitting_object_fields_leaves_them_unchanged(
    client: TestClient, register_org
) -> None:
    """MUST FIX #2 (the positive case): a PATCH that never mentions
    object_entity_id/object_value at all must leave whichever
    representation was already set completely untouched."""
    org = register_org()
    ctx = _setup_ko_with_entities(client, org["headers"])
    claim = client.post(
        "/api/v1/claims",
        json={
            "knowledge_object_id": ctx["ko"]["id"],
            "subject_entity_id": ctx["subject"]["id"],
            "predicate": "contains",
            "object_entity_id": ctx["object"]["id"],
        },
        headers=org["headers"],
    ).json()

    response = client.patch(
        f"/api/v1/claims/{claim['id']}",
        json={"predicate": "definitely_contains"},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["predicate"] == "definitely_contains"
    assert body["object_entity_id"] == ctx["object"]["id"]
    assert body["object_value"] is None
