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


def test_entity_merge_revisions_every_topic_touched_by_cross_topic_edges(client: TestClient, register_org) -> None:
    owner = register_org()
    headers = owner["headers"]
    first_topic = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Merge source topic", "object_type": "plant",
    }).json()
    second_topic = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Connected topic", "object_type": "plant",
    }).json()
    source = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": first_topic["id"], "entity_type": "compound", "canonical_name": "Mannitol A",
    }).json()
    target = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": first_topic["id"], "entity_type": "compound", "canonical_name": "Mannitol B",
    }).json()
    connected = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": second_topic["id"], "entity_type": "compound", "canonical_name": "Alhagi",
    }).json()
    edge = client.post("/api/v1/relationships", headers=headers, json={
        "subject_type": "entity", "subject_id": source["id"], "predicate": "related_to",
        "object_type": "entity", "object_id": connected["id"],
    })
    assert edge.status_code == 201, edge.text

    def latest_version(topic_id: str) -> dict:
        response = client.get(f"/api/v1/knowledge/{topic_id}/graph-versions", headers=headers)
        assert response.status_code == 200, response.text
        versions = response.json()["items"]
        assert versions
        return max(versions, key=lambda item: item["version"])

    first_topic_before = latest_version(first_topic["id"])["version"]
    second_topic_before = latest_version(second_topic["id"])["version"]
    preview = client.get(
        f"/api/v1/entities/{source['id']}/merge-preview", headers=headers,
        params={"target_entity_id": target["id"]},
    )
    assert preview.status_code == 200, preview.text
    merged = client.post(f"/api/v1/entities/{source['id']}/merge", headers=headers, json={
        "target_entity_id": target["id"], "preview_token": preview.json()["preview_token"],
        "confirm_merge": True, "notes": "Reviewed duplicate compound identity.",
    })
    assert merged.status_code == 201, merged.text

    first_topic_after = latest_version(first_topic["id"])
    assert first_topic_after["version"] > first_topic_before
    assert any(change["kind"] == "entity" and change["record_id"] == source["id"]
               for change in first_topic_after["changes"])

    second_topic_after = latest_version(second_topic["id"])
    assert second_topic_after["version"] > second_topic_before
    assert all(change["kind"] == "relationship" for change in second_topic_after["changes"])
    assert any(
        change["kind"] == "relationship" and change["record_id"] == edge.json()["id"]
        and change["after"]["subject_id"] == target["id"]
        for change in second_topic_after["changes"]
    )
