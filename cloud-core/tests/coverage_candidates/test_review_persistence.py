"""Retention, provenance, race and membership checks on the migrated PostgreSQL schema."""
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.integrations.research.base import ResearchOutcomeStatus
from app.models.audit_log import AuditLog
from app.models.enums import MappedObjectType
from app.models.evidence_conflict import EvidenceConflict
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object_share import KnowledgeObjectShare
from app.models.relationship import Relationship
from app.models.research_project import ResearchProject
from app.models.synthesis import SynthesisRun
from app.models.user import User
from app.models.wordpress_mapping import WordPressMapping
from app.services import (
    chat_research_service, conflict_service, relationship_service, wordpress_mapping_service, workspace_service,
)
from tests.test_chat_research import Provider, _enable, _request
from tests.test_knowledge_schema import _topic
from tests.test_memory_center_conflicts import _conflicting_claim
from tests.test_relationships import _setup_two_entities
from tests.test_v4_workspace import _second_user


def test_regrant_revoked_access_reuses_the_original_grant(client, db_session, register_org):
    org, other = register_org(), register_org()
    _second_user(client, org)
    topic = _topic(client, org, "Sharing permissions")
    actor = UUID(org["user"]["id"])
    oid = UUID(org["organization"]["id"])
    email = db_session.scalar(select(User.email).where(User.organization_id == oid, User.id != actor))
    path = f"/api/v1/knowledge/{topic['id']}/shares"

    def grant(address):
        return client.post(path, headers=org["headers"], json={"recipient_email": address})

    assert grant(db_session.get(User, actor).email).status_code == 422
    assert grant(db_session.get(User, UUID(other["user"]["id"])).email).status_code == 404
    assert db_session.scalar(select(KnowledgeObjectShare.id).where(KnowledgeObjectShare.owner_user_id == actor)) is None
    share = grant(email.upper())
    assert share.status_code == 201 and share.json()["recipient_email"] == email
    key = share.json()["id"]
    assert grant(email).json()["id"] == key
    assert client.delete(f"{path}/{key}", headers=org["headers"]).status_code == 204
    renewed = grant(email)
    assert renewed.status_code == 201 and renewed.json()["active"]
    assert renewed.json()["id"] == key and renewed.json()["revoked_at"] is None
    assert db_session.scalars(select(KnowledgeObjectShare.id).where(
        KnowledgeObjectShare.knowledge_object_id == UUID(topic["id"]))).all() == [UUID(key)]
    events = db_session.scalars(select(AuditLog).where(
        AuditLog.resource_id == UUID(key), AuditLog.action == "knowledge_object.share_granted")).all()
    assert len(events) == 3 and all(event.user_id == actor for event in events)


def test_mapping_audit_failure_preserves_mapping_and_system_deletion_is_attributed(
    client, db_session, register_org, monkeypatch,
):
    org = register_org()
    topic = _topic(client, org, "Publishing")
    site = client.post("/api/v1/sites", headers=org["headers"], json={
        "name": "Publisher", "domain": "publisher.example.org", "platform": "wordpress",
    })
    assert site.status_code == 201
    mapping, created = wordpress_mapping_service.upsert_mapping(
        db_session, organization_id=UUID(org["organization"]["id"]), site_id=UUID(site.json()["id"]),
        object_id=UUID(topic["id"]), object_type=MappedObjectType.KNOWLEDGE_OBJECT, installation_id=None,
        wordpress_post_id=186, wordpress_post_type="post", wordpress_url=None, remote_updated_at=None,
        actor_user_id=UUID(org["user"]["id"]),
    )
    assert created
    key = mapping.id

    def unavailable(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(wordpress_mapping_service, "record_audit_log", unavailable)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            wordpress_mapping_service.delete_mapping(db_session, mapping=mapping, actor_user_id=None)
    db_session.expire_all()
    assert db_session.get(WordPressMapping, key) is mapping
    wordpress_mapping_service.delete_mapping(db_session, mapping=mapping, actor_user_id=None)
    assert db_session.get(WordPressMapping, key) is None
    event = db_session.scalars(select(AuditLog).where(
        AuditLog.resource_id == key, AuditLog.action == "wordpress_mapping.deleted")).one()
    assert event.user_id is None and event.old_value == {"object_id": topic["id"], "wordpress_post_id": 186}


def test_deleting_chat_preserves_editor_name_and_redacts_generated_objective(client, db_session, register_org):
    org = register_org()
    _enable(db_session, org)
    request = _request(db_session, org)
    result = chat_research_service.run(
        db_session, req=request, provider=Provider(ResearchOutcomeStatus.NO_RESULT_FOUND),
    )
    project = db_session.get(ResearchProject, result.research_project_id)
    assert project and request.question in project.objective
    project.name = "Manually curated bibliography"
    db_session.commit()
    assert client.delete(
        f"/api/v1/chat/conversations/{request.conversation_id}", headers=org["headers"],
    ).status_code == 204
    db_session.refresh(project)
    assert project.name == "Manually curated bibliography"
    assert project.objective == "Conversation research content removed."


def test_synthesis_cost_ignores_missing_job_keys(db_session, register_org):
    org = register_org()
    run = SynthesisRun(
        organization_id=UUID(org["organization"]["id"]), task="Summarize records", prompt_version="1",
        ai_job_keys=[f"retired-{uuid4()}"],
    )
    db_session.add(run)
    db_session.flush()
    db_session.refresh(run)
    cost = workspace_service._run_cost(db_session, run)
    assert cost["estimated"] == 0
    assert cost["executions_with_unknown_cost"] == 0


def test_existing_conflict_without_topic_cannot_spawn_an_unscoped_gap(client, db_session, register_org):
    org = register_org()
    _, claim, evidence = _conflicting_claim(client, org)
    actor = UUID(org["user"]["id"])
    # Build the pre-synchronization state with the same verified evidence pair.
    row = db_session.scalars(select(EvidenceConflict).where(EvidenceConflict.claim_id == UUID(claim["id"]))).one()
    assert row.supporting_evidence_id == UUID(evidence[0]["id"])
    assert row.contradicting_evidence_id == UUID(evidence[1]["id"])
    linked_gap = db_session.scalars(select(KnowledgeGap).where(KnowledgeGap.source_evidence_conflict_id == row.id)).one()
    db_session.delete(linked_gap)
    db_session.flush()
    row.knowledge_object_id = None
    db_session.flush()
    assert conflict_service.detect(
        db_session, organization_id=row.organization_id, claim_id=row.claim_id, actor_user_id=actor, user_id=actor,
    ) == []
    db_session.refresh(row)
    assert row.knowledge_object_id is None and row.status == "unreviewed"
    assert db_session.scalar(select(KnowledgeGap.id).where(KnowledgeGap.source_evidence_conflict_id == row.id)) is None


@pytest.mark.parametrize("removed_before_lock", [False, True])
def test_review_count_excludes_edges_removed_between_evidence_lookup_and_row_lock(
    client, db_session, register_org, monkeypatch, removed_before_lock,
):
    org = register_org()
    headers = org["headers"]
    ctx = _setup_two_entities(client, headers)
    edge = client.post("/api/v1/relationships", headers=headers, json={
        "subject_type": "entity", "subject_id": ctx["e1"]["id"], "predicate": "contains",
        "object_type": "entity", "object_id": ctx["e2"]["id"],
    })
    assert edge.status_code == 201
    key = UUID(edge.json()["id"])
    source = client.post("/api/v1/sources", headers=headers, json={
        "source_type": "scientific_paper", "title": "Relationship review",
    }).json()
    evidence = client.post("/api/v1/evidence", headers=headers, json={
        "source_id": source["id"], "summary": "A verified finding",
    }).json()
    assert client.post(f"/api/v1/relationships/{key}/evidence", headers=headers, json={
        "evidence_id": evidence["id"], "relation": "supports",
    }).status_code == 201
    assert client.post(f"/api/v1/evidence/{evidence['id']}/review", headers=headers, json={
        "status": "verified", "note": "Reviewed source",
    }).status_code == 200
    assert client.post(f"/api/v1/relationships/{key}/reviews", headers=headers, json={
        "to_status": "validated", "notes": "Verified supporting study",
    }).status_code == 201
    fetch = db_session.scalar
    removed = []

    def remove_before_lock(statement, *args, **kwargs):
        if not removed and statement.column_descriptions[0].get("entity") is Relationship:
            removed.append(db_session.execute(delete(Relationship).where(Relationship.id == key)).rowcount)
        return fetch(statement, *args, **kwargs)

    with monkeypatch.context() as patch:
        if removed_before_lock:
            patch.setattr(db_session, "scalar", remove_before_lock)
        count = relationship_service.reopen_validated_relationships_for_evidence_change(
            db_session, organization_id=UUID(org["organization"]["id"]), actor_user_id=UUID(org["user"]["id"]),
            evidence_id=UUID(evidence["id"]), reason="Revised source",
        )
    if removed_before_lock:
        assert removed == [1] and count == 0
        assert db_session.get(Relationship, key) is None
    else:
        assert count == 1
        db_session.flush()
        db_session.expire_all()
        assert db_session.get(Relationship, key).validation_status.value == "evidence_review_required"
