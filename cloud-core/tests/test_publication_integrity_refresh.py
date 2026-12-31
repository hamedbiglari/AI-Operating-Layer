"""DB-backed tests: subsequent retraction detection during knowledge refresh (section 20.9).

A knowledge refresh re-validates the publication integrity of its sources, assesses
which claims/evidence of the knowledge object depend on a now-retracted source, and
appends a corrective KnowledgeVersion.
"""
import uuid

from sqlalchemy import select

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
from app.models.audit_log import AuditLog
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_version import KnowledgeVersion
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import knowledge_update_service, publication_integrity_service


class _RetractedProvider:
    name = "fake_retracted"

    def verify(self, query):
        return ProviderOutcome(
            provider="fake_retracted", available=True, status=S.RETRACTED,
            retraction_reason="unreliable results",
            retraction_notice_url="https://example.org/notice",
        )


def _claim_with_evidence(client, headers):
    ko = client.post("/api/v1/knowledge", json={"canonical_name": "Taranjabin", "object_type": "plant"},
                     headers=headers).json()
    e1 = client.post("/api/v1/entities", json={"knowledge_object_id": ko["id"], "entity_type": "plant",
                                               "canonical_name": "Taranjabin"}, headers=headers).json()
    claim = client.post("/api/v1/claims", json={
        "knowledge_object_id": ko["id"], "subject_entity_id": e1["id"],
        "predicate": "has_taste", "object_value": "sweet"}, headers=headers).json()
    source = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": "Paper"},
                         headers=headers).json()
    evidence = client.post("/api/v1/evidence", json={
        "source_id": source["id"], "evidence_strength": "high", "summary": "Sweet taste finding."},
        headers=headers).json()
    link = client.post("/api/v1/claim-evidence", json={
        "claim_id": claim["id"], "evidence_id": evidence["id"], "relation": "supports"}, headers=headers)
    assert link.status_code == 201, link.text
    return {"ko": ko, "claim": claim, "source": source, "evidence": evidence}


def _refresh_job(db_session, org, ko_id, source_id):
    user_id = uuid.UUID(org["user"]["id"])
    policy = AIRoutingPolicy(organization_id=uuid.UUID(org["organization"]["id"]),
                             name=f"refresh-{uuid.uuid4()}", mode="manual_single")
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=uuid.UUID(org["organization"]["id"]), job_key=f"update-{uuid.uuid4()}",
        goal="extract source claims", policy_id=policy.id, status="completed", output_contract="ktp_v1",
        stage="claim_extraction", knowledge_object_id=uuid.UUID(ko_id), created_by_user_id=user_id,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(AIJobItem(
        organization_id=job.organization_id, job_id=job.id, item_key="source-1", position=0,
        prompt="Extract all source-grounded claims", source_id=uuid.UUID(source_id), status="completed",
    ))
    db_session.flush()
    return job


def test_refresh_revalidation_detects_subsequent_retraction(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    job = _refresh_job(db_session, org, ctx["ko"]["id"], ctx["source"]["id"])

    result = knowledge_update_service.revalidate_source_integrity(
        db_session, job=job, providers=[_RetractedProvider()])

    assert result["checked"] == [ctx["source"]["id"]]
    assert result["retracted"] == [ctx["source"]["id"]]
    assert result["newly_retracted"] == [ctx["source"]["id"]]
    source = db_session.get(Source, uuid.UUID(ctx["source"]["id"]))
    assert source.publication_integrity_status == "retracted"
    assert source.scientific_evidence_eligible is False


def test_refresh_revalidation_skips_without_providers_and_keeps_status(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    source = db_session.get(Source, uuid.UUID(ctx["source"]["id"]))
    source.publication_integrity_status = "not_retracted"
    source.scientific_evidence_eligible = True
    db_session.flush()
    job = _refresh_job(db_session, org, ctx["ko"]["id"], ctx["source"]["id"])

    result = knowledge_update_service.revalidate_source_integrity(db_session, job=job, providers=[])

    assert result["skipped"] == [ctx["source"]["id"]]
    assert result["retracted"] == []
    assert source.publication_integrity_status == "not_retracted"
    assert source.scientific_evidence_eligible is True


def test_refresh_assesses_impact_and_appends_corrective_version(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    job = _refresh_job(db_session, org, ctx["ko"]["id"], ctx["source"]["id"])
    revalidation = knowledge_update_service.revalidate_source_integrity(
        db_session, job=job, providers=[_RetractedProvider()])

    impact = knowledge_update_service.assess_retraction_impact(
        db_session, organization_id=job.organization_id, knowledge_object_id=job.knowledge_object_id,
        retracted_source_ids=[uuid.UUID(s) for s in revalidation["retracted"]],
    )
    assert impact["claim_ids"] == [ctx["claim"]["id"]]
    assert impact["evidence_ids"] == [ctx["evidence"]["id"]]

    topic = db_session.get(KnowledgeObject, uuid.UUID(ctx["ko"]["id"]))
    version_before = topic.version
    version = knowledge_update_service.record_retraction_correction(
        db_session, job=job, impact=impact, revalidation=revalidation)
    assert version is not None
    assert version.version == version_before + 1
    assert version.snapshot["retraction_correction"]["job_id"] == str(job.id)
    assert version.snapshot["retraction_correction"]["affected_claim_ids"] == [ctx["claim"]["id"]]
    assert "retracted" in version.change_summary.lower()
    audit = db_session.execute(select(AuditLog).where(
        AuditLog.action == "knowledge.retraction_correction")).scalars().all()
    assert len(audit) == 1

    # The same refresh never records the corrective version twice.
    assert knowledge_update_service.record_retraction_correction(
        db_session, job=job, impact=impact, revalidation=revalidation) is None


def test_finalize_source_update_records_corrective_version_on_retraction(
    client, register_org, db_session, monkeypatch,
):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    job = _refresh_job(db_session, org, ctx["ko"]["id"], ctx["source"]["id"])
    monkeypatch.setattr(publication_integrity_service, "default_providers", lambda: [_RetractedProvider()])

    knowledge_update_service.finalize_source_update(db_session, job=job)

    versions = db_session.execute(select(KnowledgeVersion).where(
        KnowledgeVersion.knowledge_object_id == uuid.UUID(ctx["ko"]["id"]))).scalars().all()
    corrections = [v for v in versions if "retraction_correction" in v.snapshot]
    assert len(corrections) == 1
    assert corrections[0].snapshot["retraction_correction"]["newly_retracted_source_ids"] == [ctx["source"]["id"]]
    source = db_session.get(Source, uuid.UUID(ctx["source"]["id"]))
    assert source.publication_integrity_status == "retracted"
