"""Source update fingerprints, durable history, usage accounting and replay idempotency."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.ai_center import AIJob, AIJobItem, AIWorkingMemory, AIRoutingPolicy
from app.models.ai_execution import AIExecution
from app.models.document import Document
from app.models.enums import AIOperationType, AIParentType
from app.models.knowledge_component_audit import KnowledgeComponentAudit
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.knowledge_version import KnowledgeVersion
from app.models.source import Source
from app.models.user import User
from app.services import knowledge_update_service as updates
from app.services.knowledge_update_tracking import source_document_fingerprint, EXTRACTION_PROMPT_VERSION


def _topic_source_document(client, db, account, *, content="The measured result is 14 mg/L.", title="Current source"):
    response = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": f"Update test {uuid.uuid4()}", "object_type": "topic",
    })
    assert response.status_code == 201, response.text
    topic_id = uuid.UUID(response.json()["id"])
    source_response = client.post("/api/v1/sources", headers=account["headers"], json={
        "source_type": "scientific_paper", "title": title,
    })
    assert source_response.status_code == 201, source_response.text
    source_id = uuid.UUID(source_response.json()["id"])
    document_response = client.post(
        f"/api/v1/documents?source_id={source_id}", headers=account["headers"], json={
            "title": title + " full text", "content": content,
        },
    )
    assert document_response.status_code == 201, document_response.text
    return db.get(KnowledgeObject, topic_id), db.get(Source, source_id), db.get(
        Document, uuid.UUID(document_response.json()["id"]),
    )


def test_source_list_uses_content_fallback_and_excludes_only_completed_fingerprints(
    client, db_session, register_org,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    topic, source, first = _topic_source_document(client, db_session, account, content="  fallback content  ")
    _, _, second = _topic_source_document(client, db_session, account, content="A second source document")
    first.content_hash = None
    db_session.flush()
    fingerprint = source_document_fingerprint(
        source_id=source.id, source_title=source.title, document_id=first.id, document_title=first.title,
        language=first.language, content_hash=None, content=first.content,
        conversion_id=None, conversion_output_hash=None, prompt_version=EXTRACTION_PROMPT_VERSION,
    )
    policy = AIRoutingPolicy(
        organization_id=user.organization_id, name=f"updates-{uuid.uuid4()}", mode="manual_single",
    )
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=user.organization_id, job_key=f"done-{uuid.uuid4()}", goal="extract source claims",
        policy_id=policy.id, status="completed", output_contract="ktp_v1", stage="claim_extraction",
        knowledge_object_id=topic.id, created_by_user_id=user.id,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(AIJobItem(
        organization_id=user.organization_id, job_id=job.id, item_key="first", position=0,
        prompt="Extract supported claims", source_id=source.id, document_id=first.id,
        input_fingerprint=fingerprint, status="completed",
    ))
    db_session.flush()

    result = updates.list_update_sources(
        db_session, organization_id=user.organization_id, user_id=user.id,
        knowledge_object_id=topic.id, limit=1, offset=0,
    )
    assert result["total"] == 1 and result["items"][0]["document_id"] == second.id
    assert result["items"][0]["source_title"] == source.title
    page = updates.list_update_sources(
        db_session, organization_id=user.organization_id, user_id=user.id,
        knowledge_object_id=topic.id, limit=1, offset=1,
    )
    assert page["items"] == [] and page["offset"] == 1
    assert updates._sum_known([None, 4, 6]) == 10 and updates._sum_known([None]) is None


def test_finalize_source_update_records_immutable_version_and_links_audits_once(
    client, db_session, register_org,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    topic, source, document = _topic_source_document(client, db_session, account)
    policy = AIRoutingPolicy(
        organization_id=user.organization_id, name=f"finalize-{uuid.uuid4()}", mode="manual_single",
    )
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=user.organization_id, job_key=f"update-{uuid.uuid4()}", goal="extract claims",
        policy_id=policy.id, status="completed", output_contract="ktp_v1", stage="claim_extraction",
        knowledge_object_id=topic.id, created_by_user_id=user.id,
    )
    db_session.add(job)
    db_session.flush()
    package = KnowledgeTransferRecord(
        organization_id=user.organization_id, knowledge_object_id=topic.id,
        submitted_by=f"user:{user.id}", job_key=job.job_key, item_key="source-1",
        package_hash=hashlib.sha256(job.job_key.encode()).hexdigest(), raw='{"claims":[]}', ktp_version=1,
        status="reconciled", validation={"claims": [{"accepted": True}, {"accepted": False}]},
        reconciliation={"claims": [
            {"claim_id": str(uuid.uuid4()), "outcome": "new_claim", "evidence_created": 2, "links_created": 1},
            {"claim_id": str(uuid.uuid4()), "outcome": "equivalent", "evidence_created": 1, "links_created": 2},
            {"outcome": "unsupported", "evidence_created": 0, "links_created": 0},
        ]},
    )
    db_session.add(package)
    db_session.flush()
    item = AIJobItem(
        organization_id=user.organization_id, job_id=job.id, item_key="source-1", position=0,
        prompt="Extract all source-grounded claims", source_id=source.id, document_id=document.id,
        input_fingerprint="a" * 64, status="completed",
    )
    db_session.add(item)
    audit = KnowledgeComponentAudit(
        organization_id=user.organization_id, knowledge_object_id=topic.id, package_id=package.id,
        item_key="source-1", attempt=1, component_key="paragraph:1", component_kind="paragraph",
        component_text="The measured result is 14 mg/L.", component_hash=hashlib.sha256(
            b"The measured result is 14 mg/L."
        ).hexdigest(), disposition="represented", reason="An accepted claim cites the exact span.",
        prompt_version="component-audit-v1",
    )
    now = datetime.now(timezone.utc)
    execution = AIExecution(
        organization_id=user.organization_id, user_id=user.id, parent_type=AIParentType.AI_JOB.value,
        ai_job_id=job.id, knowledge_object_id=topic.id, stage="claim_extraction",
        operation_type=AIOperationType.COMPLETION.value, provider="fixture-provider", model="fixture-model",
        started_at=now - timedelta(seconds=1), completed_at=now, status="succeeded",
        input_tokens=7, output_tokens=5, total_tokens=None,
    )
    event_content = {
        "event_kind": "ai_execution", "provider": "fixture-provider", "model": "fixture-model",
        "total_tokens": 12, "input_tokens": 7, "output_tokens": 5,
    }
    working_event = AIWorkingMemory(
        organization_id=user.organization_id, job_key=job.job_key, kind="processing_checkpoint",
        status="active", source_id=source.id, document_id=document.id, item_key="source-1",
        content=event_content, content_hash=hashlib.sha256(repr(event_content).encode()).hexdigest(),
        created_by="system",
    )
    db_session.add_all([audit, execution, working_event])
    db_session.flush()

    version = updates.finalize_source_update(db_session, job=job)
    assert version is not None and version.version == topic.version
    snapshot = version.snapshot["source_update"]
    assert snapshot["job_id"] == str(job.id) and snapshot["source_ids"] == [str(source.id)]
    assert snapshot["document_ids"] == [str(document.id)] and snapshot["source_fingerprints"] == {
        str(document.id): "a" * 64,
    }
    assert snapshot["accepted_claims"] == 1 and snapshot["new_claims"] == 1
    assert snapshot["evidence_created"] == 3 and snapshot["evidence_links_created"] == 3
    assert snapshot["models"] == ["fixture-provider/fixture-model"]
    db_session.refresh(audit)
    assert audit.knowledge_version_id == version.id

    listed = updates.list_updates(
        db_session, organization_id=user.organization_id, user_id=user.id,
        knowledge_object_id=topic.id, limit=10, offset=0,
    )
    item_view = listed["items"][0]
    assert listed["total"] == 1 and item_view["knowledge_version"] == version.version
    assert item_view["progress"] == {"total": 1, "completed": 1, "failed": 0}
    assert item_view["accepted_claims"] == 1 and item_view["new_claims"] == 1
    assert item_view["ai_usage"][0]["total_tokens"] == 12
    assert item_view["source_documents"][0]["ai_usage"][0]["calls"] == 1
    assert item_view["execution_count"] == 1 and item_view["total_tokens"] == 12
    assert updates.finalize_source_update(db_session, job=job) is None
    assert db_session.scalar(select(KnowledgeVersion.id).where(
        KnowledgeVersion.knowledge_object_id == topic.id,
        KnowledgeVersion.snapshot["source_update"]["job_id"].as_string() == str(job.id),
    )) == version.id


def test_finalize_skips_nonterminal_and_no_change_jobs(db_session, register_org, client):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    topic, _, _ = _topic_source_document(client, db_session, account)
    policy = AIRoutingPolicy(
        organization_id=user.organization_id, name=f"noop-{uuid.uuid4()}", mode="manual_single",
    )
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=user.organization_id, job_key=f"noop-{uuid.uuid4()}", goal="extract claims",
        policy_id=policy.id, status="running", output_contract="ktp_v1", stage="claim_extraction",
        knowledge_object_id=topic.id,
    )
    db_session.add(job)
    db_session.flush()
    assert updates.finalize_source_update(db_session, job=job) is None
    job.status = "completed_with_failures"
    db_session.flush()
    assert updates.finalize_source_update(db_session, job=job) is None
    listed = updates.list_updates(
        db_session, organization_id=user.organization_id, user_id=user.id,
        knowledge_object_id=topic.id, limit=10, offset=0,
    )
    assert listed["total"] == 1 and listed["items"][0]["knowledge_version"] is None
    assert listed["items"][0]["progress"] == {"total": 0, "completed": 0, "failed": 0}
