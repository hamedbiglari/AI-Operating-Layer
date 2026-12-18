"""Graph history is tenant-scoped, append-only, and compares edge lifecycle transitions."""

from fastapi.testclient import TestClient


def test_graph_versions_capture_entity_claim_and_relationship_review(client: TestClient, register_org) -> None:
    org = register_org()
    headers = org["headers"]
    ko = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "History topic", "object_type": "plant",
    }).json()
    subject = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "History topic",
        "aliases": ["History alias"],
    })
    assert subject.status_code == 201, subject.text
    obj = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": ko["id"], "entity_type": "compound", "canonical_name": "Mannitol",
    }).json()
    claim = client.post("/api/v1/claims", headers=headers, json={
        "knowledge_object_id": ko["id"], "subject_entity_id": subject.json()["id"],
        "predicate": "contains", "object_entity_id": obj["id"],
    })
    assert claim.status_code == 201, claim.text
    claim_id = claim.json()["id"]

    before_review = client.get(f"/api/v1/knowledge/{ko['id']}/graph-versions", headers=headers)
    assert before_review.status_code == 200, before_review.text
    versions_before = before_review.json()["items"]
    assert versions_before
    from_version = max(version["version"] for version in versions_before)
    created_kinds = {
        item["kind"]
        for version in versions_before
        for item in version["changes"]
    }
    assert {"entity", "entity_alias_event", "claim", "relationship"} <= created_kinds

    approved = client.post(f"/api/v1/claims/{claim_id}/review", headers=headers,
                           json={"status": "approved", "note": "Reviewed for graph history."})
    assert approved.status_code == 200, approved.text
    versions_after = client.get(f"/api/v1/knowledge/{ko['id']}/graph-versions", headers=headers).json()["items"]
    latest = max(version["version"] for version in versions_after)

    comparison = client.get(
        f"/api/v1/knowledge/{ko['id']}/graph-versions/compare",
        headers=headers,
        params={"from_version": from_version, "to_version": latest},
    )
    assert comparison.status_code == 200, comparison.text
    transitions = comparison.json()["relationship_status_transitions"]
    assert any(item["field"] == "validation_status" and item["from"] == "candidate"
               and item["to"] == "evidence_review_required" for item in transitions)


def test_graph_history_is_scoped_to_organization(client: TestClient, register_org) -> None:
    owner = register_org()
    other = register_org()
    ko = client.post("/api/v1/knowledge", headers=owner["headers"], json={
        "canonical_name": "Private graph", "object_type": "plant",
    }).json()
    client.post("/api/v1/entities", headers=owner["headers"], json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Private entity",
    })
    response = client.get(f"/api/v1/knowledge/{ko['id']}/graph-versions", headers=other["headers"])
    assert response.status_code == 404
