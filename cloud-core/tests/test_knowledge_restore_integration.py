"""Point-in-time restore preserves version history and graph ownership."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.entity import Entity
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.evidence import Evidence
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_version import KnowledgeVersion


def test_restore_history_is_paginated_and_rejects_stale_or_missing_points_without_writes(
    client, db_session, register_org,
):
    account = register_org()
    created = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": "Versioned restoration", "object_type": "topic", "description": "Stable metadata.",
    })
    assert created.status_code == 201, created.text
    knowledge_id = uuid.UUID(created.json()["id"])
    head = db_session.scalar(select(KnowledgeObject.version).where(KnowledgeObject.id == knowledge_id))
    graph_head = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc())) or 0

    history = client.get(f"/api/v1/knowledge/{knowledge_id}/history-points", headers=account["headers"],
                         params={"limit": 1, "offset": 0})
    assert history.status_code == 200 and history.json()["total"] >= 1
    assert len(history.json()["items"]) == 1

    stale = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=account["headers"], json={
        "target_knowledge_version": 1, "target_graph_version": graph_head,
        "expected_knowledge_version": head + 1, "expected_graph_version": graph_head,
    })
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "CONFLICT"
    missing = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=account["headers"], json={
        "target_knowledge_version": head + 1, "target_graph_version": graph_head,
        "expected_knowledge_version": head, "expected_graph_version": graph_head,
    })
    assert missing.status_code == 404
    db_session.expire_all()
    assert db_session.scalar(select(KnowledgeObject.version).where(KnowledgeObject.id == knowledge_id)) == head
    assert (db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc())) or 0) == graph_head


def test_restore_refuses_legacy_metadata_without_complete_category_provenance(client, db_session, register_org):
    account = register_org()
    created = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": "Legacy category snapshot", "object_type": "topic", "description": "Current text.",
    })
    assert created.status_code == 201, created.text
    knowledge_id = uuid.UUID(created.json()["id"])
    version = db_session.scalar(select(KnowledgeVersion).where(
        KnowledgeVersion.knowledge_object_id == knowledge_id,
        KnowledgeVersion.version == 1,
    ))
    legacy_snapshot = dict(version.snapshot)
    legacy_snapshot.pop("category_id", None)
    version.snapshot = legacy_snapshot
    db_session.flush()
    graph_head = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc())) or 0

    response = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=account["headers"], json={
        "target_knowledge_version": 1, "target_graph_version": graph_head,
        "expected_knowledge_version": 1, "expected_graph_version": graph_head,
    })
    assert response.status_code == 409
    assert "Exact metadata restore is unavailable" in response.json()["error"]["message"]
    assert db_session.get(KnowledgeObject, knowledge_id).description == "Current text."


def test_restore_rejects_metadata_and_graph_versions_that_never_coexisted(client, db_session, register_org):
    account = register_org()
    headers = account["headers"]
    created = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Paired history", "object_type": "topic", "description": "Version one.",
    })
    assert created.status_code == 201, created.text
    knowledge_id = uuid.UUID(created.json()["id"])
    initial_graph = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc())) or 0

    entity = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": str(knowledge_id), "entity_type": "plant", "canonical_name": "Paired entity",
    })
    assert entity.status_code == 201, entity.text
    current_graph = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc()))
    updated = client.patch(f"/api/v1/knowledge/{knowledge_id}", headers=headers, json={
        "description": "Version two.", "change_summary": "Update metadata after the graph change.",
    })
    assert updated.status_code == 200 and updated.json()["version"] == 2

    impossible = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=headers, json={
        "target_knowledge_version": 2, "target_graph_version": initial_graph,
        "expected_knowledge_version": 2, "expected_graph_version": current_graph,
    })
    assert impossible.status_code == 409
    assert "never formed one saved history point" in impossible.json()["error"]["message"]
    assert db_session.get(KnowledgeObject, knowledge_id).description == "Version two."


def test_restore_unmerges_entity_state_without_deleting_merge_provenance(client, db_session, register_org):
    from sqlalchemy import func

    from app.models.entity_merge_event import EntityMergeEvent

    account = register_org()
    headers = account["headers"]
    topic = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Merge restoration", "object_type": "topic",
    })
    assert topic.status_code == 201, topic.text
    knowledge_id = uuid.UUID(topic.json()["id"])
    target = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": str(knowledge_id), "entity_type": "plant", "canonical_name": "Current label",
    })
    source = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": str(knowledge_id), "entity_type": "plant", "canonical_name": "Legacy label",
    })
    assert target.status_code == source.status_code == 201
    source_id = uuid.UUID(source.json()["id"])
    target_graph = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc()))
    preview = client.get(f"/api/v1/entities/{source_id}/merge-preview", headers=headers,
                         params={"target_entity_id": target.json()["id"]})
    assert preview.status_code == 200 and preview.json()["mergeable"] is True
    merged = client.post(f"/api/v1/entities/{source_id}/merge", headers=headers, json={
        "target_entity_id": target.json()["id"], "preview_token": preview.json()["preview_token"],
        "confirm_merge": True, "notes": "Owner confirmed these labels refer to the same entity.",
    })
    assert merged.status_code == 201, merged.text
    merged_head = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc()))
    assert merged_head > target_graph
    assert db_session.scalar(select(func.count()).select_from(EntityMergeEvent).where(
        EntityMergeEvent.source_entity_id == source_id,
    )) == 1

    restored = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=headers, json={
        "target_knowledge_version": 1, "target_graph_version": target_graph,
        "expected_knowledge_version": 1, "expected_graph_version": merged_head,
    })
    assert restored.status_code == 200, restored.text
    db_session.expire_all()
    source_entity = db_session.get(Entity, source_id)
    assert source_entity.merged_into_entity_id is None and source_entity.merged_at is None
    assert db_session.scalar(select(func.count()).select_from(EntityMergeEvent).where(
        EntityMergeEvent.source_entity_id == source_id,
    )) == 1
    assert restored.json()["history_preserved"] is True


def test_restore_metadata_and_graph_to_one_saved_point_without_rewriting_history(client, db_session, register_org):
    account = register_org()
    headers = account["headers"]
    created = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Coffee", "object_type": "ingredient", "description": "Original description",
    })
    assert created.status_code == 201, created.text
    knowledge_id = uuid.UUID(created.json()["id"])
    assert created.json()["version"] == 1

    entity_response = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": str(knowledge_id), "entity_type": "substance", "canonical_name": "Caffeine",
    })
    assert entity_response.status_code == 201, entity_response.text
    entity_id = uuid.UUID(entity_response.json()["id"])
    obj = db_session.get(KnowledgeObject, knowledge_id)
    graph_head = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc()))
    assert graph_head == 1

    updated = client.patch(f"/api/v1/knowledge/{knowledge_id}", headers=headers, json={
        "canonical_name": "Coffee extract", "description": "Updated formulation",
        "change_summary": "Clarified the product name",
    })
    assert updated.status_code == 200 and updated.json()["version"] == 2
    points = client.get(f"/api/v1/knowledge/{knowledge_id}/history-points", headers=headers)
    assert points.status_code == 200
    saved_points = {(item["knowledge_version"], item["graph_version"]) for item in points.json()["items"]}
    assert (1, 0) in saved_points and (2, 1) in saved_points

    stale = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=headers, json={
        "target_knowledge_version": 1, "target_graph_version": 0,
        "expected_knowledge_version": 1, "expected_graph_version": 1,
    })
    assert stale.status_code == 409

    restored = client.post(f"/api/v1/knowledge/{knowledge_id}/restore", headers=headers, json={
        "target_knowledge_version": 1, "target_graph_version": 0,
        "expected_knowledge_version": 2, "expected_graph_version": 1,
    })
    assert restored.status_code == 200, restored.text
    assert restored.json()["history_preserved"] is True
    assert restored.json()["changes"] == {"knowledge_metadata": True, "graph_records": 1}
    db_session.refresh(obj)
    assert (obj.canonical_name, obj.description, obj.version) == ("Coffee", "Original description", 3)
    assert db_session.get(Entity, entity_id) is None
    assert [row.version for row in db_session.scalars(select(KnowledgeVersion).where(
        KnowledgeVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeVersion.version))] == [1, 2, 3]
    assert db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == knowledge_id,
    ).order_by(KnowledgeGraphVersion.version.desc())) == 2
    after_restore = client.get(f"/api/v1/knowledge/{knowledge_id}/history-points", headers=headers).json()
    assert after_restore["total"] >= points.json()["total"]


def test_restore_rejects_foreign_owner_and_never_touches_other_tenant(client, db_session, register_org):
    owner, other = register_org(), register_org()
    created = client.post("/api/v1/knowledge", headers=owner["headers"], json={
        "canonical_name": "Owner private topic", "object_type": "topic",
    })
    assert created.status_code == 201
    object_id = created.json()["id"]
    body = {
        "target_knowledge_version": 1, "target_graph_version": 0,
        "expected_knowledge_version": 1, "expected_graph_version": 0,
    }
    assert client.post(f"/api/v1/knowledge/{object_id}/restore", headers=other["headers"], json=body).status_code == 404
    obj = db_session.get(KnowledgeObject, uuid.UUID(object_id))
    assert obj.canonical_name == "Owner private topic" and obj.version == 1


def test_restore_removes_then_recovers_claim_evidence_graph_without_rewriting_history(
    client, db_session, register_org,
):
    from sqlalchemy import delete

    from app.models.source import Source

    account = register_org()
    headers = account["headers"]
    topic = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Restore graph topic", "object_type": "plant",
    })
    assert topic.status_code == 201, topic.text
    topic_id = uuid.UUID(topic.json()["id"])
    subject = client.post("/api/v1/entities", headers=headers, json={
        "knowledge_object_id": str(topic_id), "entity_type": "plant", "canonical_name": "Restore plant",
    })
    assert subject.status_code == 201, subject.text
    target_graph_version = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
    ).order_by(KnowledgeGraphVersion.version.desc()))

    source = client.post("/api/v1/sources", headers=headers, json={
        "source_type": "user_upload", "title": "Restore evidence source",
    })
    assert source.status_code == 201, source.text
    document = client.post(f"/api/v1/documents?source_id={source.json()['id']}", headers=headers,
                           json={"title": "Restore evidence text", "content": "Restore plant contains 37 mg/L."})
    assert document.status_code == 201, document.text
    claim = client.post("/api/v1/claims", headers=headers, json={
        "knowledge_object_id": str(topic_id), "subject_entity_id": subject.json()["id"],
        "predicate": "contains", "object_value": "37 mg/L",
    })
    assert claim.status_code == 201, claim.text
    evidence = client.post("/api/v1/evidence", headers=headers, json={
        "source_id": source.json()["id"], "document_id": document.json()["id"],
        "summary": "The uploaded text states 37 mg/L.", "population": "the reported sample",
    })
    assert evidence.status_code == 201, evidence.text
    link = client.post("/api/v1/claim-evidence", headers=headers, json={
        "claim_id": claim.json()["id"], "evidence_id": evidence.json()["id"],
        "relation": "supports", "notes": "Exact source statement.",
    })
    assert link.status_code == 201, link.text
    before = db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
    ).order_by(KnowledgeGraphVersion.version.desc()))
    assert before > target_graph_version

    def restore(target_graph, expected_graph):
        return client.post(f"/api/v1/knowledge/{topic_id}/restore", headers=headers, json={
            "target_knowledge_version": 1, "target_graph_version": target_graph,
            "expected_knowledge_version": 1, "expected_graph_version": expected_graph,
        })

    removed = restore(target_graph_version, before)
    assert removed.status_code == 200, removed.text
    assert removed.json()["changes"]["graph_records"] >= 3
    assert db_session.get(Claim, uuid.UUID(claim.json()["id"])) is None
    assert db_session.get(Evidence, uuid.UUID(evidence.json()["id"])) is None
    assert db_session.get(ClaimEvidence, uuid.UUID(link.json()["id"])) is None
    after_remove = removed.json()["head"]["graph_version"]
    assert after_remove > before

    recovered = restore(before, after_remove)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["history_preserved"] is True
    assert db_session.get(Claim, uuid.UUID(claim.json()["id"])) is not None
    assert db_session.get(Evidence, uuid.UUID(evidence.json()["id"])) is not None
    recovered_link = db_session.get(ClaimEvidence, uuid.UUID(link.json()["id"]))
    assert recovered_link is not None and recovered_link.notes == "Exact source statement."

    source_id = uuid.UUID(source.json()["id"])
    current_graph_version = recovered.json()["head"]["graph_version"]
    db_session.execute(delete(Source).where(Source.id == source_id))
    db_session.flush()
    assert db_session.scalar(select(Source.id).where(Source.id == source_id)) is None
    unavailable_source = restore(before, current_graph_version)
    assert unavailable_source.status_code == 409
    assert unavailable_source.json()["error"]["code"] == "CONFLICT"
    assert unavailable_source.json()["error"]["message"] == "Recorded history points outside this organization's data."
    assert db_session.scalar(select(KnowledgeGraphVersion.version).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
    ).order_by(KnowledgeGraphVersion.version.desc())) == current_graph_version
