"""Incremental extraction followed by an auditable new draft knowledge version.

Each refresh pins a private source/document snapshot. Repeated requests for that
snapshot reuse the same row and AI jobs; a version is written only after every
new document produced linked evidence and the synthesis coverage audit finished.
"""
from __future__ import annotations

import hashlib
import json
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.context_assembly import Budgets
from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.entity import Entity
from app.models.evidence import Evidence
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_refresh import KnowledgeRefresh
from app.models.knowledge_version import KnowledgeVersion
from app.models.source import Source
from app.models.synthesis import SynthesisRun, SynthesisUnit
from app.services import knowledge_transfer_job_service, synthesis_service
from app.services.audit import record_audit_log
from app.services.knowledge_service import _serialize_snapshot, get_knowledge_object_or_404


def _topic(db: Session, *, object_id: UUID, org: UUID, owner: UUID) -> KnowledgeObject:
    return get_knowledge_object_or_404(db, object_id=object_id, organization_id=org, user_id=owner)


def _owned(db: Session, *, refresh_id: UUID, object_id: UUID, org: UUID, owner: UUID,
           lock: bool = False) -> KnowledgeRefresh:
    q = select(KnowledgeRefresh).where(KnowledgeRefresh.id == refresh_id,
        KnowledgeRefresh.knowledge_object_id == object_id, KnowledgeRefresh.organization_id == org,
        KnowledgeRefresh.owner_user_id == owner)
    row = db.scalar(q.with_for_update() if lock else q)
    if row is None:
        raise HTTPException(404, "Knowledge refresh not found")
    return row


def out(db: Session, row: KnowledgeRefresh) -> dict:
    run = db.scalar(select(SynthesisRun).where(SynthesisRun.knowledge_refresh_id == row.id,
                                                  SynthesisRun.organization_id == row.organization_id))
    return {"id": str(row.id), "knowledge_object_id": str(row.knowledge_object_id),
            "status": row.status, "failure_reason": row.failure_reason,
            "source_count": len({d["source_id"] for d in row.source_manifest}),
            "new_document_count": len(row.new_document_ids),
            "extraction_jobs": len(row.extraction_job_keys or {}),
            "synthesis_run_id": str(run.id) if run else None,
            "synthesis_status": run.status if run else None,
            "synthesis_audit": run.audit if run and run.status in ("completed", "completed_with_gaps") else None,
            "version": row.version_number, "created_at": row.created_at, "updated_at": row.updated_at}


def start(db: Session, *, object_id: UUID, org: UUID, owner: UUID, policy_id: UUID) -> KnowledgeRefresh:
    topic = db.scalar(select(KnowledgeObject).where(KnowledgeObject.id == object_id,
        KnowledgeObject.organization_id == org, KnowledgeObject.owner_user_id == owner).with_for_update())
    if topic is None:
        raise HTTPException(404, "Knowledge object not found")
    policy = db.scalar(select(AIRoutingPolicy).where(AIRoutingPolicy.id == policy_id,
        AIRoutingPolicy.organization_id == org))
    if policy is None or not ((policy.owner_user_id == owner and policy.funding_source == "personal") or
                              (policy.owner_user_id is None and policy.funding_source in
                               ("central_free", "central_credit"))):
        raise HTTPException(404, "Selectable AI profile not found")

    source_ids = db.execute(text("""SELECT l.source_id FROM knowledge_source_list l
        JOIN sources s ON s.id=l.source_id WHERE l.knowledge_id=:topic
        AND s.organization_id=:org AND s.owner_user_id=:owner AND s.archived_at IS NULL
        ORDER BY l.source_id"""), {"topic": object_id, "org": org, "owner": owner}).scalars().all()
    if not source_ids:
        raise HTTPException(409, "Attach at least one of your sources to this knowledge object first")
    sources = db.execute(select(Source).where(Source.id.in_(source_ids), Source.organization_id == org,
                                               Source.owner_user_id == owner)).scalars().all()
    if len(sources) != len(source_ids):
        raise HTTPException(409, "A selected source is no longer available")
    documents = db.execute(select(Document).where(Document.organization_id == org,
        Document.source_id.in_(source_ids)).order_by(Document.source_id, Document.id)).scalars().all()
    readable = {d.source_id for d in documents if (d.content or "").strip()}
    missing = [str(s.id) for s in sources if s.id not in readable]
    if missing:
        raise HTTPException(409, {"message": "Wait for ingestion or upload readable content for every source",
                                  "source_ids": missing[:20], "missing_count": len(missing)})
    manifest = [{"source_id": str(d.source_id), "document_id": str(d.id),
                 "content_sha256": hashlib.sha256((d.content or "").encode("utf-8")).hexdigest(),
                 "document_version": d.version} for d in documents if (d.content or "").strip()]
    digest = hashlib.sha256(json.dumps({"sources": sorted(str(s) for s in source_ids),
                                       "documents": manifest}, sort_keys=True).encode("utf-8")).hexdigest()
    existing = db.scalar(select(KnowledgeRefresh).where(KnowledgeRefresh.knowledge_object_id == object_id,
        KnowledgeRefresh.manifest_hash == digest, KnowledgeRefresh.owner_user_id == owner))
    if existing is not None:
        return existing
    active = db.scalar(select(KnowledgeRefresh.id).where(KnowledgeRefresh.knowledge_object_id == object_id,
        KnowledgeRefresh.organization_id == org, KnowledgeRefresh.owner_user_id == owner,
        KnowledgeRefresh.status.in_(("preparing", "extracting", "synthesizing"))).limit(1))
    if active:
        raise HTTPException(409, "Finish or review the previous knowledge refresh before starting another")
    last = db.scalar(select(KnowledgeRefresh).where(KnowledgeRefresh.knowledge_object_id == object_id,
        KnowledgeRefresh.organization_id == org, KnowledgeRefresh.owner_user_id == owner,
        KnowledgeRefresh.status == "completed").order_by(KnowledgeRefresh.version_number.desc()))
    previous = {d["document_id"]: d["content_sha256"] for d in (last.source_manifest if last else [])}
    new_ids = [d["document_id"] for d in manifest if previous.get(d["document_id"]) != d["content_sha256"]]
    if not new_ids and last and {d["source_id"] for d in manifest} == {d["source_id"] for d in last.source_manifest}:
        raise HTTPException(409, "No new or changed source content since the last completed version")
    # KTP extraction needs a named subject. Seed the topic itself only when it has none.
    if not db.scalar(select(Entity.id).where(Entity.organization_id == org,
                                            Entity.knowledge_object_id == object_id).limit(1)):
        db.add(Entity(organization_id=org, knowledge_object_id=object_id,
                      entity_type=topic.object_type, canonical_name=topic.canonical_name,
                      language=topic.language))
    row = KnowledgeRefresh(organization_id=org, knowledge_object_id=object_id, owner_user_id=owner,
                           policy_id=policy_id, manifest_hash=digest, source_manifest=manifest,
                           new_document_ids=new_ids, extraction_job_keys={}, status="preparing")
    db.add(row)
    record_audit_log(db, organization_id=org, user_id=owner, action="knowledge.refresh_requested",
                     resource_type="knowledge_object", resource_id=object_id,
                     new_value={"source_count": len(source_ids), "new_document_count": len(new_ids),
                                "manifest_hash": digest})
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.scalar(select(KnowledgeRefresh).where(KnowledgeRefresh.knowledge_object_id == object_id,
            KnowledgeRefresh.manifest_hash == digest, KnowledgeRefresh.owner_user_id == owner))
        if row is None:
            raise
    return row


def _linked_evidence(db: Session, row: KnowledgeRefresh) -> tuple[set[str], dict[str, set[str]]]:
    allowed = {UUID(d["source_id"]) for d in row.source_manifest}
    stmt = select(Evidence.id, Evidence.source_id, Evidence.document_id).join(
        ClaimEvidence, ClaimEvidence.evidence_id == Evidence.id).join(
        Claim, Claim.id == ClaimEvidence.claim_id).join(Source, Source.id == Evidence.source_id).where(
            Claim.knowledge_object_id == row.knowledge_object_id, Claim.organization_id == row.organization_id,
            ClaimEvidence.organization_id == row.organization_id, Evidence.organization_id == row.organization_id,
            Source.organization_id == row.organization_id, Source.owner_user_id == row.owner_user_id,
            Evidence.source_id.in_(allowed))
    rows = db.execute(stmt).all()
    return ({str(sid) for _, sid, _ in rows},
            {str(doc): {str(eid) for eid, _, document_id in rows if document_id == doc}
             for _, _, doc in rows if doc is not None})


def _manifest_current(db: Session, row: KnowledgeRefresh) -> bool:
    expected_sources = {d["source_id"] for d in row.source_manifest}
    selected = db.execute(text("""SELECT s.id FROM knowledge_source_list l JOIN sources s ON s.id=l.source_id
        WHERE l.knowledge_id=:topic AND s.organization_id=:org AND s.owner_user_id=:owner
        AND s.archived_at IS NULL"""), {"topic": row.knowledge_object_id,
                                       "org": row.organization_id, "owner": row.owner_user_id}).scalars().all()
    if {str(sid) for sid in selected} != expected_sources:
        return False
    docs = db.execute(select(Document).where(Document.organization_id == row.organization_id,
        Document.source_id.in_([UUID(sid) for sid in expected_sources]))).scalars().all()
    readable = {str(d.id): hashlib.sha256((d.content or "").encode("utf-8")).hexdigest()
                for d in docs if (d.content or "").strip()}
    return readable == {entry["document_id"]: entry["content_sha256"] for entry in row.source_manifest}


def advance(db: Session, *, refresh_id: UUID, object_id: UUID, org: UUID, owner: UUID) -> tuple[KnowledgeRefresh, list[UUID], UUID | None]:
    row = _owned(db, refresh_id=refresh_id, object_id=object_id, org=org, owner=owner, lock=True)
    if row.status == "completed":
        return row, [], None
    _topic(db, object_id=object_id, org=org, owner=owner)
    if not _manifest_current(db, row):
        row.status, row.failure_reason = "blocked", "Selected sources changed; start a new refresh for the current snapshot"
        db.commit()
        return row, [], None
    dispatched: list[UUID] = []
    keys = dict(row.extraction_job_keys or {})
    remaining = [doc for doc in row.new_document_ids if doc not in keys]
    if remaining:
        for doc in remaining[:5]:
            job, created, _ = knowledge_transfer_job_service.create_document_extraction_job(
                db, organization_id=org, user_id=owner, document_id=UUID(doc),
                knowledge_object_id=object_id, policy_id=row.policy_id)
            keys[doc] = job.job_key
            row.extraction_job_keys = dict(keys)
            row.status, row.failure_reason = "extracting", None
            db.commit()
            if created or job.status == "queued":
                dispatched.append(job.id)
        return row, dispatched, None
    if keys:
        jobs = db.execute(select(AIJob).where(AIJob.organization_id == org,
                                              AIJob.job_key.in_(list(keys.values())))).scalars().all()
        if len(jobs) != len(keys):
            row.status, row.failure_reason = "blocked", "An extraction job is missing; retry after restoring its checkpoint"
            db.commit()
            return row, [], None
        failures = [j.job_key for j in jobs if j.status in ("failed", "cancelled", "completed_with_failures")]
        if failures:
            row.status, row.failure_reason = "blocked", "Extraction needs review: " + ", ".join(failures[:5])
            db.commit()
            return row, [], None
        stopped = [j for j in jobs if j.status in ("blocked", "paused", "pause_requested", "cancel_requested")]
        if stopped:
            row.status, row.failure_reason = "blocked", "Resume the stopped AI job in AI Center: " + ", ".join(
                j.job_key + (" (" + j.stop_reason + ")" if j.stop_reason else "") for j in stopped[:5])
            db.commit()
            return row, [], None
        if any(j.status != "completed" for j in jobs):
            row.status = "extracting"
            db.commit()
            return row, [], None
    used, document_evidence = _linked_evidence(db, row)
    added_sources = {d["source_id"] for d in row.source_manifest if d["document_id"] in row.new_document_ids}
    missing_documents = set(row.new_document_ids) - set(document_evidence)
    if missing_documents or added_sources - used:
        row.status = "blocked"
        row.failure_reason = ("New documents have no linked claim/evidence to synthesize: " +
                              ", ".join(sorted(missing_documents)[:10]))
        db.commit()
        return row, [], None
    run = db.scalar(select(SynthesisRun).where(SynthesisRun.knowledge_refresh_id == row.id,
                                               SynthesisRun.organization_id == org))
    if run is None:
        topic = _topic(db, object_id=object_id, org=org, owner=owner)
        try:
            run = synthesis_service.create_run(db, organization_id=org, user_id=owner,
                knowledge_object_id=object_id, task=("Create a complete revised draft for " + topic.canonical_name +
                    ". Account for new, old, conflicting, and uncertain evidence; cite unit identifiers and state gaps."),
                budgets=Budgets(context_tokens=24000, max_output_tokens=4000), policy_id=row.policy_id,
                allow_partial=False, source_owner_user_id=owner,
                allowed_source_ids={UUID(d["source_id"]) for d in row.source_manifest},
                knowledge_refresh_id=row.id)
        except IntegrityError:
            db.rollback()
            run = db.scalar(select(SynthesisRun).where(SynthesisRun.knowledge_refresh_id == row.id,
                                                       SynthesisRun.organization_id == org))
            if run is None:
                raise
        if run.status == "queued":
            row.status, row.failure_reason = "synthesizing", None
            db.commit()
            return row, [], run.id
    if run.status in ("blocked", "failed", "cancelled"):
        row.status, row.failure_reason = "blocked", run.failure_reason or "Synthesis stopped; review the run"
        db.commit()
        return row, [], None
    if run.status not in ("completed", "completed_with_gaps"):
        row.status = "synthesizing"
        db.commit()
        return row, [], None
    if not run.result_text or not run.audit or run.pending_units or run.omitted_units:
        row.status, row.failure_reason = "blocked", "Synthesis has no complete audited result; review its coverage ledger"
        db.commit()
        return row, [], None
    topic = db.scalar(select(KnowledgeObject).where(KnowledgeObject.id == object_id,
        KnowledgeObject.organization_id == org, KnowledgeObject.owner_user_id == owner).with_for_update())
    if topic is None:
        raise HTTPException(404, "Knowledge object not found")
    units = db.execute(select(SynthesisUnit).where(SynthesisUnit.run_id == run.id,
        SynthesisUnit.organization_id == org).order_by(SynthesisUnit.unit_key)).scalars().all()
    represented_evidence = {e for u in units if u.status != "omitted" for e in u.evidence_ids}
    absent = [doc for doc in row.new_document_ids if not document_evidence.get(doc, set()) & represented_evidence]
    if absent:
        row.status, row.failure_reason = "blocked", "Some new documents were not represented: " + ", ".join(absent[:10])
        db.commit()
        return row, [], None
    topic.version += 1
    db.flush()
    snapshot = _serialize_snapshot(topic)
    snapshot["generation"] = {
        "review_status": "draft", "content": run.result_text, "synthesis_run_id": str(run.id),
        "source_manifest": row.source_manifest, "new_source_ids": sorted(added_sources),
        "unit_ledger": [{"unit_key": u.unit_key, "claim_id": str(u.claim_id) if u.claim_id else None,
                         "evidence_ids": u.evidence_ids, "source_ids": u.source_ids, "status": u.status}
                        for u in units], "audit": run.audit,
    }
    db.add(KnowledgeVersion(organization_id=org, knowledge_object_id=object_id,
                            version=topic.version, snapshot=snapshot,
                            change_summary="Regenerated from selected source snapshot (draft)", created_by=owner))
    row.version_number, row.status, row.failure_reason = topic.version, "completed", None
    record_audit_log(db, organization_id=org, user_id=owner, action="knowledge.refresh_completed",
                     resource_type="knowledge_object", resource_id=object_id,
                     new_value={"version": topic.version, "run_id": str(run.id),
                                "new_source_ids": sorted(added_sources), "manifest_hash": row.manifest_hash})
    db.commit()
    return row, [], None
