"""§22: traceable refresh version records and consistency verification."""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
from app.models.ai_execution import AIExecution
from app.models.document import Document
from app.models.enums import AIOperationType, AIParentType
from app.models.knowledge_internal_link import KnowledgeInternalLink
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.knowledge_version import KnowledgeVersion
from app.models.knowledge_web_search import KnowledgeWebSearchRun
from app.models.source import Source
from app.models.user import User
from app.services import knowledge_update_service as updates


def _topic_source_document(client, db, account):
    response = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": f"Refresh trace {uuid.uuid4()}", "object_type": "topic",
    })
    assert response.status_code == 201, response.text
    topic_id = uuid.UUID(response.json()["id"])
    source_response = client.post("/api/v1/sources", headers=account["headers"], json={
        "source_type": "scientific_paper", "title": "Refresh source",
    })
    assert source_response.status_code == 201, source_response.text
    source_id = uuid.UUID(source_response.json()["id"])
    document_response = client.post(
        f"/api/v1/documents?source_id={source_id}", headers=account["headers"], json={
            "title": "Refresh source full text", "content": "The measured result is 14 mg/L.",
        },
    )
    assert document_response.status_code == 201, document_response.text
    return (db.get(KnowledgeObject, topic_id), db.get(Source, source_id),
            db.get(Document, uuid.UUID(document_response.json()["id"])))


def _completed_update_job(db, account, topic, source, document, *, fingerprint="a" * 64):
    user = db.get(User, uuid.UUID(account["user"]["id"]))
    policy = AIRoutingPolicy(
        organization_id=user.organization_id, name=f"refresh-{uuid.uuid4()}", mode="manual_single",
    )
    db.add(policy)
    db.flush()
    job = AIJob(
        organization_id=user.organization_id, job_key=f"refresh-{uuid.uuid4()}", goal="extract claims",
        policy_id=policy.id, status="completed", output_contract="ktp_v1", stage="claim_extraction",
        knowledge_object_id=topic.id, created_by_user_id=user.id, stop_reason="completed",
    )
    db.add(job)
    db.flush()
    db.add(AIJobItem(
        organization_id=user.organization_id, job_id=job.id, item_key="source-1", position=0,
        prompt="Extract source-grounded claims", source_id=source.id, document_id=document.id,
        input_fingerprint=fingerprint, status="completed",
    ))
    package = KnowledgeTransferRecord(
        organization_id=user.organization_id, knowledge_object_id=topic.id,
        submitted_by=f"user:{user.id}", job_key=job.job_key, item_key="source-1",
        package_hash=hashlib.sha256(job.job_key.encode()).hexdigest(), raw='{"claims":[]}', ktp_version=1,
        status="reconciled", validation={"claims": [{"accepted": True}]},
        reconciliation={"claims": [
            {"claim_id": str(uuid.uuid4()), "outcome": "new_claim", "evidence_created": 1, "links_created": 1},
        ]},
    )
    db.add(package)
    now = datetime.now(timezone.utc)
    db.add(AIExecution(
        organization_id=user.organization_id, user_id=user.id, parent_type=AIParentType.AI_JOB.value,
        ai_job_id=job.id, knowledge_object_id=topic.id, stage="claim_extraction",
        operation_type=AIOperationType.COMPLETION.value, provider="fixture-provider", model="fixture-model",
        started_at=now - timedelta(seconds=1), completed_at=now, status="succeeded",
    ))
    db.flush()
    return job


def test_finalize_source_update_records_full_section22_trace(client, register_org, db_session):
    account = register_org()
    topic, source, document = _topic_source_document(client, db_session, account)
    version_before = topic.version
    job = _completed_update_job(db_session, account, topic, source, document)

    version = updates.finalize_source_update(db_session, job=job)
    assert version is not None
    record = version.snapshot["source_update"]
    assert record["previous_version"] == version_before
    assert record["new_version"] == version.version == version_before + 1
    assert record["timestamp"]
    assert record["execution_mode"] == "manual"
    assert record["processing_status"] == "completed"
    assert record["stop_reason"] == "completed"
    assert record["added_source_ids"] == [str(source.id)]
    assert record["updated_source_ids"] == []
    assert record["removed_or_excluded_source_ids"] == []
    assert record["newly_identified_retracted_source_ids"] == []
    assert record["evidence_changes"]["evidence_created"] == 1
    assert record["content_changes"]["previous_version"] == version_before
    assert record["content_changes"]["new_version"] == version.version
    assert record["model_information"]["models"] == ["fixture-provider/fixture-model"]
    assert record["model_information"]["execution_ids"]
    assert version.created_at is not None


def test_execution_mode_is_automatic_when_linked_run_has_schedule(client, register_org, db_session):
    account = register_org()
    topic, source, document = _topic_source_document(client, db_session, account)
    job = _completed_update_job(db_session, account, topic, source, document)
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    db_session.add(KnowledgeWebSearchRun(
        organization_id=user.organization_id, owner_user_id=user.id, knowledge_object_id=topic.id,
        mode="manual_update", provider="brave", status="completed", requested_depth=20,
        refresh_options={"schedule_id": str(uuid.uuid4())}, knowledge_update_job_id=job.id,
        knowledge_update_status="processing",
    ))
    db_session.flush()

    version = updates.finalize_source_update(db_session, job=job)
    assert version.snapshot["source_update"]["execution_mode"] == "automatic"


def test_updated_source_is_detected_when_its_fingerprint_changes(client, register_org, db_session):
    account = register_org()
    topic, source, document = _topic_source_document(client, db_session, account)
    first_job = _completed_update_job(db_session, account, topic, source, document, fingerprint="a" * 64)
    assert updates.finalize_source_update(db_session, job=first_job) is not None

    second_job = _completed_update_job(db_session, account, topic, source, document, fingerprint="b" * 64)
    second = updates.finalize_source_update(db_session, job=second_job)
    assert second is not None
    record = second.snapshot["source_update"]
    assert record["added_source_ids"] == []
    assert record["updated_source_ids"] == [str(source.id)]


def _knowledge_with_claim(client, headers):
    ko = client.post("/api/v1/knowledge", json={"canonical_name": "Saffron consistency",
                                                "object_type": "plant"}, headers=headers).json()
    entity = client.post("/api/v1/entities", json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Saffron",
    }, headers=headers).json()
    claim = client.post("/api/v1/claims", json={
        "knowledge_object_id": ko["id"], "subject_entity_id": entity["id"],
        "predicate": "has_active_compound", "object_value": "safranal",
    }, headers=headers).json()
    source = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": "Saffron paper"},
                         headers=headers).json()
    evidence = client.post("/api/v1/evidence", json={
        "source_id": source["id"], "evidence_strength": "high", "summary": "Safranal is present.",
    }, headers=headers).json()
    link = client.post("/api/v1/claim-evidence", json={
        "claim_id": claim["id"], "evidence_id": evidence["id"], "relation": "supports",
    }, headers=headers)
    assert link.status_code == 201, link.text
    return {"ko": ko, "entity": entity, "claim": claim, "source": source, "evidence": evidence}


def test_consistency_endpoint_reports_consistent_knowledge(client, register_org, db_session):
    org = register_org()
    ctx = _knowledge_with_claim(client, org["headers"])
    response = client.get(f"/api/v1/knowledge/{ctx['ko']['id']}/consistency", headers=org["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["consistent"] is True
    assert body["issues"] == []
    checks = body["checks"]
    assert checks["content_citations"]["claims"] == 1
    assert checks["content_citations"]["orphan_evidence_links"] == 0
    assert checks["source_inventories"]["sources"] == 1
    assert checks["reference_lists"]["available"] is False
    assert checks["scientific_evidence_eligibility"]["consistent"] is True
    assert checks["internal_links"]["consistent"] is True


def test_consistency_detects_retracted_evidence_without_correction(client, register_org, db_session):
    org = register_org()
    ctx = _knowledge_with_claim(client, org["headers"])
    source = db_session.get(Source, uuid.UUID(ctx["source"]["id"]))
    source.publication_integrity_status = "retracted"
    source.scientific_evidence_eligible = False
    db_session.flush()

    response = client.get(f"/api/v1/knowledge/{ctx['ko']['id']}/consistency", headers=org["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["consistent"] is False
    assert "scientific_evidence_eligibility" in body["issues"]
    eligibility = body["checks"]["scientific_evidence_eligibility"]
    assert eligibility["retracted_source_ids"] == [ctx["source"]["id"]]
    assert eligibility["uncorrected_retracted_source_ids"] == [ctx["source"]["id"]]


def test_consistency_counts_approved_internal_links(client, register_org, db_session):
    org = register_org()
    ctx = _knowledge_with_claim(client, org["headers"])
    target = client.post("/api/v1/knowledge", json={"canonical_name": "Safranal",
                                                    "object_type": "compound"},
                         headers=org["headers"]).json()
    user = db_session.get(User, uuid.UUID(org["user"]["id"]))
    db_session.add(KnowledgeInternalLink(
        organization_id=user.organization_id, source_knowledge_object_id=uuid.UUID(ctx["ko"]["id"]),
        target_knowledge_object_id=uuid.UUID(target["id"]), surface_term="safranal",
        matched_alias="Safranal", match_method="canonical_name", status="approved",
        reviewed_by_user_id=user.id, reviewed_at=datetime.now(timezone.utc),
    ))
    db_session.flush()

    response = client.get(f"/api/v1/knowledge/{ctx['ko']['id']}/consistency", headers=org["headers"])
    body = response.json()
    assert body["consistent"] is True
    assert body["checks"]["internal_links"]["approved"] == 1
    assert body["checks"]["internal_links"]["broken_approved_links"] == []