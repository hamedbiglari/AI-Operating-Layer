"""Read and finalize source-driven Knowledge Object updates.

A Knowledge update is one AIJob containing one or more extracted source documents.
The canonical claims/evidence are created only by KTP validation and reconciliation.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session

from app.models.ai_center import AIJob, AIJobItem, AIWorkingMemory
from app.models.ai_execution import AIExecution
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.evidence import Evidence
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_component_audit import KnowledgeComponentAudit
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.knowledge_version import KnowledgeVersion
from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.models.publication_integrity import is_retracted
from app.models.source import Source
from app.services import (
    knowledge_service,
    knowledge_update_tracking,
    knowledge_web_search_service,
    publication_integrity_service,
)
from app.services.audit import record_audit_log

_DB_ID_BATCH_SIZE = 5_000


def list_update_sources(
    db: Session, *, organization_id: UUID, user_id: UUID,
    knowledge_object_id: UUID, limit: int, offset: int, search_run_id: UUID | None = None,
) -> dict:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_object_id, organization_id=organization_id, user_id=user_id,
    )
    query = select(
        Document.id.label("document_id"),
        Document.title.label("document_title"),
        Document.extraction_status.label("extraction_status"),
        Document.updated_at.label("updated_at"),
        Document.content_hash.label("content_hash"),
        Document.language.label("language"),
        Document.source_id.label("document_source_id"),
        Source.id.label("source_id"),
        Source.title.label("source_title"),
        DocumentConversion.id.label("conversion_id"),
        DocumentConversion.output_hash.label("conversion_output_hash"),
    ).join(Source, Source.id == Document.source_id).outerjoin(
        DocumentConversion, and_(
            DocumentConversion.organization_id == Document.organization_id,
            DocumentConversion.document_id == Document.id,
            DocumentConversion.is_current.is_(True),
        ),
    ).where(
        Document.organization_id == organization_id,
        Source.organization_id == organization_id,
        Source.owner_user_id == user_id,
        Document.content.is_not(None),
        func.trim(Document.content) != "",
    )
    if search_run_id is not None:
        from app.services import source_refresh
        search = knowledge_web_search_service.get_run(
            db, run_id=search_run_id, organization_id=organization_id, user_id=user_id)
        if search.knowledge_object_id != knowledge_object_id:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        selected_source_ids = select(KnowledgeWebSearchResult.source_id).join(
            KnowledgeWebSearchRun,
            and_(
                KnowledgeWebSearchRun.id == KnowledgeWebSearchResult.run_id,
                KnowledgeWebSearchRun.organization_id == KnowledgeWebSearchResult.organization_id,
            ),
        ).where(
            KnowledgeWebSearchRun.organization_id == organization_id,
            KnowledgeWebSearchRun.knowledge_object_id == knowledge_object_id,
            KnowledgeWebSearchRun.id == search_run_id,
            KnowledgeWebSearchResult.organization_id == organization_id,
            KnowledgeWebSearchResult.selected.is_(True),
            KnowledgeWebSearchResult.import_status == "succeeded",
            KnowledgeWebSearchResult.source_id.is_not(None),
        )
        query = query.where(Document.source_id.in_(selected_source_ids))
        if search.provider == source_refresh.PROVIDER:
            from app.models.sync_job import SyncJob
            from sqlalchemy import String, cast
            # Only the document returned by this exact job may enter the update.
            ready = select(SyncJob.id).join(
                KnowledgeWebSearchResult, KnowledgeWebSearchResult.ingestion_job_id == SyncJob.id
            ).where(
                SyncJob.organization_id == organization_id, SyncJob.owner_user_id == user_id,
                KnowledgeWebSearchResult.run_id == search.id,
                KnowledgeWebSearchResult.organization_id == organization_id,
                KnowledgeWebSearchResult.source_id == Document.source_id,
                KnowledgeWebSearchResult.selected.is_(True),
                KnowledgeWebSearchResult.import_status == "succeeded",
                SyncJob.payload["result"]["document_id"].as_string() == cast(Document.id, String),
                SyncJob.payload["refresh_check"]["state"].as_string().in_(
                    ("text_changed", "raw_changed", "text_equal_only", "unverified")),
            ).correlate(Document)
            query = query.where(ready.exists())
    rows = db.execute(query.order_by(Document.created_at.desc(), Document.id)).all()
    missing_hash_ids = [row.document_id for row in rows if not row.content_hash]
    content_by_id = {}
    for start in range(0, len(missing_hash_ids), _DB_ID_BATCH_SIZE):
        content_by_id.update(db.execute(select(Document.id, Document.content).where(
            Document.organization_id == organization_id,
            Document.id.in_(missing_hash_ids[start:start + _DB_ID_BATCH_SIZE]),
        )).all())
    processed = knowledge_update_tracking.completed_document_fingerprints(
        db, organization_id=organization_id, knowledge_object_id=knowledge_object_id,
    )
    available = []
    for row in rows:
        fingerprint = knowledge_update_tracking.source_document_fingerprint(
            source_id=row.source_id, source_title=row.source_title,
            document_id=row.document_id, document_title=row.document_title,
            language=row.language, content_hash=row.content_hash,
            content=content_by_id.get(row.document_id),
            conversion_id=row.conversion_id, conversion_output_hash=row.conversion_output_hash,
            prompt_version=knowledge_update_tracking.EXTRACTION_PROMPT_VERSION,
        )
        if fingerprint in processed.get(row.document_id, set()):
            continue
        available.append({
            "document_id": row.document_id,
            "document_title": row.document_title,
            "source_id": row.source_id,
            "source_title": row.source_title,
            "extraction_status": getattr(row.extraction_status, "value", row.extraction_status),
            "updated_at": row.updated_at,
        })
    total = len(available)
    return {"items": available[offset:offset + limit], "total": total, "limit": limit, "offset": offset}

def _sum_known(values: list[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def _execution_tokens(execution: AIExecution) -> int | None:
    if execution.total_tokens is not None:
        return execution.total_tokens
    if execution.input_tokens is not None and execution.output_tokens is not None:
        return execution.input_tokens + execution.output_tokens
    return None


def list_updates(
    db: Session, *, organization_id: UUID, user_id: UUID,
    knowledge_object_id: UUID, limit: int, offset: int,
) -> dict:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_object_id, organization_id=organization_id, user_id=user_id,
    )
    base = select(AIJob).where(
        AIJob.organization_id == organization_id,
        AIJob.knowledge_object_id == knowledge_object_id,
        AIJob.output_contract == "ktp_v1",
        AIJob.stage == "claim_extraction",
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    jobs = db.scalars(base.order_by(AIJob.created_at.desc(), AIJob.id)
                      .limit(limit).offset(offset)).all()
    if not jobs:
        return {"items": [], "total": total, "limit": limit, "offset": offset}

    job_ids = [job.id for job in jobs]
    job_keys = [job.job_key for job in jobs]
    job_items = db.execute(select(
        AIJobItem.job_id,
        AIJobItem.item_key,
        AIJobItem.position,
        AIJobItem.source_id,
        AIJobItem.document_id,
        AIJobItem.status,
        AIJobItem.failure_reason,
    ).where(
        AIJobItem.organization_id == organization_id,
        AIJobItem.job_id.in_(job_ids),
    ).order_by(AIJobItem.job_id, AIJobItem.position)).all()
    executions = db.scalars(select(AIExecution).where(
        AIExecution.organization_id == organization_id,
        AIExecution.ai_job_id.in_(job_ids),
    ).order_by(AIExecution.started_at, AIExecution.id)).all()
    packages = db.execute(select(
        KnowledgeTransferRecord.id,
        KnowledgeTransferRecord.job_key,
        KnowledgeTransferRecord.status,
        KnowledgeTransferRecord.invalid_reason,
        KnowledgeTransferRecord.validation,
        KnowledgeTransferRecord.reconciliation,
        KnowledgeTransferRecord.created_at,
    ).where(
        KnowledgeTransferRecord.organization_id == organization_id,
        KnowledgeTransferRecord.knowledge_object_id == knowledge_object_id,
        KnowledgeTransferRecord.job_key.in_(job_keys),
    ).order_by(KnowledgeTransferRecord.created_at, KnowledgeTransferRecord.id)).all()
    state_rows = db.scalars(select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id == organization_id,
        AIWorkingMemory.job_key.in_(job_keys),
        AIWorkingMemory.kind.in_(("job_state", "processing_checkpoint", "ai_handoff", "next_action")),
    ).order_by(AIWorkingMemory.created_at, AIWorkingMemory.id)).all()
    items_by_job: dict[UUID, list] = defaultdict(list)
    executions_by_job: dict[UUID, list[AIExecution]] = defaultdict(list)
    packages_by_key: dict[str, list[KnowledgeTransferRecord]] = defaultdict(list)
    events_by_key: dict[str, list[dict]] = defaultdict(list)
    for event in state_rows:
        content = event.content if isinstance(event.content, dict) else {}
        events_by_key[event.job_key].append({
            "kind": content.get("event_kind") or event.kind,
            "created_at": content.get("started_at") or event.created_at,
            "completed_at": content.get("completed_at"),
            "status": content.get("status"),
            "reason": content.get("reason") or content.get("stop_reason") or content.get("failure_reason"),
            "action": content.get("action"),
            "provider": content.get("provider"),
            "model": content.get("model"),
            "input_tokens": content.get("input_tokens"),
            "output_tokens": content.get("output_tokens"),
            "total_tokens": content.get("total_tokens"),
            "stage": event.stage,
            "item_key": event.item_key,
            "source_id": event.source_id,
            "document_id": event.document_id,
        })
    for item in job_items:
        items_by_job[item.job_id].append(item)
    for execution in executions:
        executions_by_job[execution.ai_job_id].append(execution)
    for package in packages:
        packages_by_key[package.job_key].append(package)
    for events in events_by_key.values():
        events.sort(key=lambda event: str(event.get("created_at") or ""))

    source_ids = {item.source_id for item in job_items if item.source_id is not None}
    document_ids = {item.document_id for item in job_items if item.document_id is not None}
    source_rows = db.execute(select(Source.id, Source.title).where(
        Source.organization_id == organization_id,
        Source.id.in_(source_ids or {UUID(int=0)}),
    )).all()
    document_rows = db.execute(select(Document.id, Document.title).where(
        Document.organization_id == organization_id,
        Document.id.in_(document_ids or {UUID(int=0)}),
    )).all()
    sources = {row.id: row for row in source_rows}
    documents = {row.id: row for row in document_rows}

    version_job_id = KnowledgeVersion.snapshot["source_update"]["job_id"].as_string()
    versions = db.execute(select(KnowledgeVersion.version, version_job_id).where(
        KnowledgeVersion.organization_id == organization_id,
        KnowledgeVersion.knowledge_object_id == knowledge_object_id,
    ).order_by(KnowledgeVersion.version.desc())).all()
    version_by_job = {}
    for version_number, job_id in versions:
        if job_id and job_id not in version_by_job:
            version_by_job[job_id] = version_number

    result_items = []
    for job in jobs:
        source_documents = {}
        for item in items_by_job[job.id]:
            if item.source_id is None or item.document_id is None:
                continue
            key = (item.source_id, item.document_id)
            source = sources.get(item.source_id)
            document = documents.get(item.document_id)
            source_documents[key] = {
                "source_id": item.source_id,
                "source_title": source.title if source else None,
                "document_id": item.document_id,
                "document_title": document.title if document else None,
                "ai_usage": [],
            }
        source_usage = defaultdict(dict)
        for event in events_by_key[job.job_key]:
            if (event["kind"] != "ai_execution" or event["source_id"] is None
                    or event["document_id"] is None):
                continue
            provider, model = event["provider"], event["model"]
            if not provider or not model:
                continue
            doc_key = (event["source_id"], event["document_id"])
            usage = source_usage[doc_key].setdefault((provider, model), {
                "provider": provider, "model": model, "calls": 0, "tokens": [],
            })
            usage["calls"] += 1
            usage["tokens"].append(event["total_tokens"])
        for doc_key, usages in source_usage.items():
            source_documents[doc_key]["ai_usage"] = [{
                "provider": usage["provider"],
                "model": usage["model"],
                "calls": usage["calls"],
                "total_tokens": _sum_known(usage["tokens"]),
            } for usage in usages.values()]
        job_executions = executions_by_job[job.id]
        usage_map = {}
        for execution in job_executions:
            key = (execution.provider, execution.model)
            usage = usage_map.setdefault(key, {
                "provider": execution.provider, "model": execution.model,
                "calls": 0, "input": [], "output": [], "total": [],
            })
            usage["calls"] += 1
            usage["input"].append(execution.input_tokens)
            usage["output"].append(execution.output_tokens)
            usage["total"].append(_execution_tokens(execution))
        ai_usage = [{
            "provider": usage["provider"],
            "model": usage["model"],
            "calls": usage["calls"],
            "input_tokens": _sum_known(usage["input"]),
            "output_tokens": _sum_known(usage["output"]),
            "total_tokens": _sum_known(usage["total"]),
        } for usage in usage_map.values()]
        measured_tokens = sum(usage["total_tokens"] or 0 for usage in ai_usage)
        for usage in ai_usage:
            usage["share_percent"] = (
                round(100 * usage["total_tokens"] / measured_tokens, 1)
                if measured_tokens and usage["total_tokens"] is not None else None
            )

        job_packages = packages_by_key[job.job_key]
        changed_outcomes = []
        accepted_claims = 0
        for package in job_packages:
            accepted_claims += sum(
                1 for claim in (package.validation or {}).get("claims", []) if claim.get("accepted")
            )
            for outcome in (package.reconciliation or {}).get("claims", []):
                if (outcome.get("outcome") in ("new_claim", "variant")
                        or outcome.get("evidence_created", 0) or outcome.get("links_created", 0)):
                    changed_outcomes.append(outcome)
        failed_items = []
        for item in items_by_job[job.id]:
            if item.status != "failed":
                continue
            source = sources.get(item.source_id) if item.source_id else None
            document = documents.get(item.document_id) if item.document_id else None
            failed_items.append({
                "item_key": item.item_key,
                "reason": item.failure_reason,
                "source_id": item.source_id,
                "source_title": source.title if source else None,
                "document_id": item.document_id,
                "document_title": document.title if document else None,
            })

        result_items.append({
            "job_id": job.id,
            "job_key": job.job_key,
            "status": job.status,
            "stop_reason": job.stop_reason,
            "created_at": job.created_at,
            "updated_at": job.updated_at,
            "source_documents": list(source_documents.values()),
            "progress": {
                "total": len(items_by_job[job.id]),
                "completed": sum(1 for item in items_by_job[job.id] if item.status == "completed"),
                "failed": len(failed_items),
            },
            "retry_count": job.retry_count,
            "switch_count": job.switch_count,
            "ai_usage": ai_usage,
            "input_tokens": _sum_known([execution.input_tokens for execution in job_executions]),
            "output_tokens": _sum_known([execution.output_tokens for execution in job_executions]),
            "total_tokens": _sum_known([_execution_tokens(execution) for execution in job_executions]),
            "execution_count": len(job_executions),
            "accepted_claims": accepted_claims,
            "new_claims": len({
                outcome.get("claim_id") for outcome in changed_outcomes
                if outcome.get("outcome") in ("new_claim", "variant")
            }),
            "evidence_created": sum(int(outcome.get("evidence_created") or 0) for outcome in changed_outcomes),
            "evidence_links_created": sum(int(outcome.get("links_created") or 0) for outcome in changed_outcomes),
            "knowledge_version": version_by_job.get(str(job.id)),
            "failures": failed_items,
            "packages": [{
                "id": package.id, "status": package.status, "invalid_reason": package.invalid_reason,
                "created_at": package.created_at,
            } for package in job_packages],
            "events": events_by_key[job.job_key],
        })
    return {"items": result_items, "total": total, "limit": limit, "offset": offset}


def _prior_source_state(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
) -> tuple[set[str], dict[str, str]]:
    """Source ids and document fingerprints recorded in earlier versions of this object."""
    versions = db.scalars(select(KnowledgeVersion).where(
        KnowledgeVersion.organization_id == organization_id,
        KnowledgeVersion.knowledge_object_id == knowledge_object_id,
    ).order_by(KnowledgeVersion.version)).all()
    source_ids: set[str] = set()
    fingerprints: dict[str, str] = {}
    for version in versions:
        snapshot = version.snapshot or {}
        update_block = snapshot.get("source_update") or {}
        source_ids.update(str(value) for value in (update_block.get("source_ids") or []))
        fingerprints.update({
            str(key): str(value)
            for key, value in (update_block.get("source_fingerprints") or {}).items()
            if value is not None
        })
        correction = snapshot.get("retraction_correction") or {}
        source_ids.update(str(value) for value in (correction.get("retracted_source_ids") or []))
    return source_ids, fingerprints


def _execution_mode(db: Session, *, job: AIJob) -> str:
    """Manual vs automatic: a run created by a refresh schedule is automatic (section 22)."""
    options = db.scalar(select(KnowledgeWebSearchRun.refresh_options).where(
        KnowledgeWebSearchRun.organization_id == job.organization_id,
        KnowledgeWebSearchRun.knowledge_update_job_id == job.id,
    ).limit(1))
    if isinstance(options, dict) and options.get("schedule_id"):
        return "automatic"
    return "manual"


def finalize_source_update(db: Session, *, job: AIJob) -> KnowledgeVersion | None:
    """Append one content-linked KnowledgeVersion after a completed KTP update job."""
    if job.output_contract != "ktp_v1" or job.knowledge_object_id is None:
        return None
    if job.status not in ("completed", "completed_with_failures"):
        return None

    # Master prompt section 20.9: a knowledge refresh re-checks publication
    # integrity, assesses which claims/evidence depend on a now-retracted source
    # and appends a corrective version when the retraction affects this object.
    revalidation = revalidate_source_integrity(db, job=job)
    if revalidation["retracted"]:
        impact = assess_retraction_impact(
            db,
            organization_id=job.organization_id,
            knowledge_object_id=job.knowledge_object_id,
            retracted_source_ids=[UUID(source_id) for source_id in revalidation["retracted"]],
        )
        record_retraction_correction(db, job=job, impact=impact, revalidation=revalidation)

    packages = db.execute(select(
        KnowledgeTransferRecord.id,
        KnowledgeTransferRecord.validation,
        KnowledgeTransferRecord.reconciliation,
    ).where(
        KnowledgeTransferRecord.organization_id == job.organization_id,
        KnowledgeTransferRecord.knowledge_object_id == job.knowledge_object_id,
        KnowledgeTransferRecord.job_key == job.job_key,
    ).order_by(KnowledgeTransferRecord.created_at, KnowledgeTransferRecord.id)).all()
    changed_outcomes = []
    accepted_claims = 0
    for package in packages:
        accepted_claims += sum(
            1 for claim in (package.validation or {}).get("claims", []) if claim.get("accepted")
        )
        for outcome in (package.reconciliation or {}).get("claims", []):
            if (outcome.get("outcome") in ("new_claim", "variant")
                    or outcome.get("evidence_created", 0) or outcome.get("links_created", 0)):
                changed_outcomes.append(outcome)
    if not changed_outcomes:
        knowledge_web_search_service.finalize_linked_update(
            db, organization_id=job.organization_id, job_id=job.id, version_id=None,
        )
        return None

    topic = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == job.knowledge_object_id,
        KnowledgeObject.organization_id == job.organization_id,
    ).with_for_update())
    if topic is None:
        knowledge_web_search_service.finalize_linked_update(
            db, organization_id=job.organization_id, job_id=job.id, version_id=None,
        )
        return None
    already_recorded = db.scalar(select(KnowledgeVersion.id).where(
        KnowledgeVersion.organization_id == job.organization_id,
        KnowledgeVersion.knowledge_object_id == job.knowledge_object_id,
        KnowledgeVersion.snapshot["source_update"]["job_id"].as_string() == str(job.id),
    ).limit(1))
    if already_recorded is not None:
        package_ids = [package.id for package in packages]
        if package_ids:
            db.execute(update(KnowledgeComponentAudit).where(
                KnowledgeComponentAudit.organization_id == job.organization_id,
                KnowledgeComponentAudit.package_id.in_(package_ids),
                KnowledgeComponentAudit.knowledge_version_id.is_(None),
            ).values(knowledge_version_id=already_recorded))
        knowledge_web_search_service.finalize_linked_update(
            db, organization_id=job.organization_id, job_id=job.id, version_id=already_recorded,
        )
        return None

    job_items = db.execute(select(
        AIJobItem.source_id, AIJobItem.document_id, AIJobItem.input_fingerprint, AIJobItem.status,
    ).where(
        AIJobItem.organization_id == job.organization_id,
        AIJobItem.job_id == job.id,
    )).all()
    items_by_document: dict[UUID, list] = defaultdict(list)
    for item in job_items:
        if item.document_id is not None:
            items_by_document[item.document_id].append(item)
    completed_items = [
        item for items in items_by_document.values()
        if all(item.status == "completed" for item in items)
        for item in items
    ]
    source_ids = sorted({str(item.source_id) for item in completed_items if item.source_id is not None})
    document_ids = sorted({str(item.document_id) for item in completed_items if item.document_id is not None})
    source_fingerprints = {}
    for document_id, items in items_by_document.items():
        if not all(item.status == "completed" for item in items):
            continue
        fingerprints = {item.input_fingerprint for item in items}
        if len(fingerprints) == 1 and None not in fingerprints:
            source_fingerprints[str(document_id)] = next(iter(fingerprints))
    claim_ids = sorted({outcome.get("claim_id") for outcome in changed_outcomes if outcome.get("claim_id")})
    new_claim_ids = {
        outcome.get("claim_id") for outcome in changed_outcomes
        if outcome.get("outcome") in ("new_claim", "variant") and outcome.get("claim_id")
    }
    executions = db.scalars(select(AIExecution).where(
        AIExecution.organization_id == job.organization_id,
        AIExecution.ai_job_id == job.id,
    ).order_by(AIExecution.started_at, AIExecution.id)).all()
    models = sorted({f"{execution.provider}/{execution.model}" for execution in executions})
    evidence_created = sum(int(outcome.get("evidence_created") or 0) for outcome in changed_outcomes)
    evidence_links_created = sum(int(outcome.get("links_created") or 0) for outcome in changed_outcomes)

    previous_version = topic.version
    topic.version += 1
    db.flush()
    snapshot = knowledge_service._serialize_snapshot(topic)
    prior_source_ids, prior_fingerprints = _prior_source_state(
        db, organization_id=job.organization_id, knowledge_object_id=job.knowledge_object_id,
    )
    added_source_ids = sorted(set(source_ids) - prior_source_ids)
    updated_document_ids = sorted(
        document_id for document_id, fingerprint in source_fingerprints.items()
        if document_id in prior_fingerprints and prior_fingerprints[document_id] != fingerprint
    )
    updated_source_ids = sorted({
        str(item.source_id) for item in completed_items
        if item.source_id is not None and str(item.document_id) in updated_document_ids
    })
    removed_source_ids = sorted(prior_source_ids - set(source_ids))
    excluded_source_ids = sorted(set(revalidation["retracted"]))
    newly_retracted_source_ids = sorted(set(revalidation["newly_retracted"]))
    recorded_at = datetime.now(timezone.utc)
    change_summary = (f"Updated from {len(document_ids)} source document(s): "
                      f"{len(new_claim_ids)} new or variant claim(s), {evidence_created} new evidence item(s)")
    snapshot["source_update"] = {
        "job_id": str(job.id),
        "job_key": job.job_key,
        "previous_version": previous_version,
        "new_version": topic.version,
        "timestamp": recorded_at.isoformat(),
        "execution_mode": _execution_mode(db, job=job),
        "processing_status": job.status,
        "stop_reason": job.stop_reason,
        "source_ids": source_ids,
        "document_ids": document_ids,
        "source_fingerprints": source_fingerprints,
        "added_source_ids": added_source_ids,
        "updated_source_ids": updated_source_ids,
        "removed_or_excluded_source_ids": sorted(set(removed_source_ids) | set(excluded_source_ids)),
        "newly_identified_retracted_source_ids": newly_retracted_source_ids,
        "package_ids": [str(package.id) for package in packages],
        "claim_ids": claim_ids,
        "accepted_claims": accepted_claims,
        "new_claims": len(new_claim_ids),
        "evidence_created": evidence_created,
        "evidence_links_created": evidence_links_created,
        "evidence_changes": {
            "claims_accepted": accepted_claims,
            "claims_new_or_variant": len(new_claim_ids),
            "changed_claim_ids": claim_ids,
            "evidence_created": evidence_created,
            "evidence_links_created": evidence_links_created,
        },
        "content_changes": {
            "summary": change_summary,
            "previous_version": previous_version,
            "new_version": topic.version,
        },
        "models": models,
        "model_information": {
            "models": models,
            "execution_ids": [str(execution.id) for execution in executions],
        },
    }
    version = KnowledgeVersion(
        organization_id=job.organization_id,
        knowledge_object_id=topic.id,
        version=topic.version,
        snapshot=snapshot,
        change_summary=change_summary,
        created_by=job.created_by_user_id,
        created_at=recorded_at,
    )
    db.add(version)
    record_audit_log(
        db,
        organization_id=job.organization_id,
        user_id=job.created_by_user_id,
        action="knowledge.sources_updated",
        resource_type="knowledge_object",
        resource_id=topic.id,
        new_value={
            "version": topic.version, "job_id": str(job.id), "source_ids": source_ids,
            "document_ids": document_ids, "source_fingerprints": source_fingerprints,
            "claim_ids": claim_ids,
            "evidence_created": evidence_created, "evidence_links_created": evidence_links_created,
        },
    )
    db.flush()
    package_ids = [package.id for package in packages]
    if package_ids:
        db.execute(update(KnowledgeComponentAudit).where(
            KnowledgeComponentAudit.organization_id == job.organization_id,
            KnowledgeComponentAudit.package_id.in_(package_ids),
            KnowledgeComponentAudit.knowledge_version_id.is_(None),
        ).values(knowledge_version_id=version.id))
    knowledge_web_search_service.finalize_linked_update(
        db, organization_id=job.organization_id, job_id=job.id, version_id=version.id,
    )
    return version


def _job_source_ids(db: Session, *, job: AIJob) -> list[UUID]:
    rows = db.scalars(select(AIJobItem.source_id).where(
        AIJobItem.organization_id == job.organization_id,
        AIJobItem.job_id == job.id,
        AIJobItem.source_id.is_not(None),
    )).all()
    return sorted(set(rows))


def revalidate_source_integrity(db: Session, *, job: AIJob, providers: list | None = None) -> dict:
    """Re-check publication integrity of the sources in a knowledge refresh (20.9).

    A refresh re-reads sources that may have been retracted since they were first
    verified. Without verification providers the existing status is kept: a
    refresh must never downgrade a verified source to pending.
    """
    source_ids = _job_source_ids(db, job=job)
    result: dict = {"checked": [], "retracted": [], "newly_retracted": [], "skipped": []}
    if not source_ids:
        return result
    resolved = list(providers) if providers is not None else publication_integrity_service.default_providers()
    sources = db.scalars(select(Source).where(
        Source.organization_id == job.organization_id,
        Source.id.in_(source_ids),
    )).all()
    for source in sources:
        if not resolved:
            result["skipped"].append(str(source.id))
            continue
        was_retracted = is_retracted(source.publication_integrity_status)
        record = publication_integrity_service.verify_source_integrity(
            db, source=source, providers=resolved, actor_user_id=job.created_by_user_id, commit=False,
        )
        result["checked"].append(str(source.id))
        if is_retracted(record.status):
            result["retracted"].append(str(source.id))
            if not was_retracted:
                result["newly_retracted"].append(str(source.id))
    return result


def assess_retraction_impact(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID, retracted_source_ids: list[UUID],
) -> dict:
    """Claims and evidence of one knowledge object that depend on retracted sources (20.9)."""
    if not retracted_source_ids:
        return {"claim_ids": [], "evidence_ids": [], "claim_count": 0, "evidence_count": 0}
    rows = db.execute(
        select(Claim.id, Evidence.id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == Claim.id)
        .join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
        .where(
            Claim.organization_id == organization_id,
            Claim.knowledge_object_id == knowledge_object_id,
            Evidence.organization_id == organization_id,
            Evidence.source_id.in_(retracted_source_ids),
        )
    ).all()
    claim_ids = sorted({str(claim_id) for claim_id, _ in rows})
    evidence_ids = sorted({str(evidence_id) for _, evidence_id in rows})
    return {
        "claim_ids": claim_ids,
        "evidence_ids": evidence_ids,
        "claim_count": len(claim_ids),
        "evidence_count": len(evidence_ids),
    }


def record_retraction_correction(
    db: Session, *, job: AIJob, impact: dict, revalidation: dict,
) -> KnowledgeVersion | None:
    """Append a corrective KnowledgeVersion when a refresh finds retracted sources (20.9)."""
    if not impact["claim_ids"] and not impact["evidence_ids"]:
        return None
    topic = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == job.knowledge_object_id,
        KnowledgeObject.organization_id == job.organization_id,
    ).with_for_update())
    if topic is None:
        return None
    already_recorded = db.scalar(select(KnowledgeVersion.id).where(
        KnowledgeVersion.organization_id == job.organization_id,
        KnowledgeVersion.knowledge_object_id == job.knowledge_object_id,
        KnowledgeVersion.snapshot["retraction_correction"]["job_id"].as_string() == str(job.id),
    ).limit(1))
    if already_recorded is not None:
        return None
    previous_version = topic.version
    topic.version += 1
    db.flush()
    snapshot = knowledge_service._serialize_snapshot(topic)
    recorded_at = datetime.now(timezone.utc)
    correction_summary = (
        f"Corrective version: {impact['claim_count']} claim(s) and {impact['evidence_count']} "
        "evidence item(s) affected by retracted source(s); retracted findings are excluded from scientific use"
    )
    snapshot["retraction_correction"] = {
        "job_id": str(job.id),
        "job_key": job.job_key,
        "previous_version": previous_version,
        "new_version": topic.version,
        "timestamp": recorded_at.isoformat(),
        "execution_mode": _execution_mode(db, job=job),
        "processing_status": job.status,
        "stop_reason": job.stop_reason,
        "retracted_source_ids": revalidation["retracted"],
        "newly_retracted_source_ids": revalidation["newly_retracted"],
        "newly_identified_retracted_source_ids": revalidation["newly_retracted"],
        "affected_claim_ids": impact["claim_ids"],
        "affected_evidence_ids": impact["evidence_ids"],
        "evidence_changes": {
            "affected_claim_ids": impact["claim_ids"],
            "affected_evidence_ids": impact["evidence_ids"],
            "claim_count": impact["claim_count"],
            "evidence_count": impact["evidence_count"],
        },
        "content_changes": {
            "summary": correction_summary,
            "previous_version": previous_version,
            "new_version": topic.version,
        },
    }
    version = KnowledgeVersion(
        organization_id=job.organization_id,
        knowledge_object_id=topic.id,
        version=topic.version,
        snapshot=snapshot,
        change_summary=correction_summary,
        created_by=job.created_by_user_id,
        created_at=recorded_at,
    )
    db.add(version)
    record_audit_log(
        db,
        organization_id=job.organization_id,
        user_id=job.created_by_user_id,
        action="knowledge.retraction_correction",
        resource_type="knowledge_object",
        resource_id=topic.id,
        new_value={
            "version": topic.version,
            "job_id": str(job.id),
            "retracted_source_ids": revalidation["retracted"],
            "newly_retracted_source_ids": revalidation["newly_retracted"],
            "affected_claim_ids": impact["claim_ids"],
            "affected_evidence_ids": impact["evidence_ids"],
        },
    )
    from app.services import knowledge_gap_service

    knowledge_gap_service.record_retraction_gap(
        db,
        organization_id=job.organization_id,
        knowledge_object_id=job.knowledge_object_id,
        retracted_source_ids=list(revalidation["retracted"]),
        affected_claim_ids=list(impact["claim_ids"]),
        affected_evidence_ids=list(impact["evidence_ids"]),
        actor_user_id=job.created_by_user_id,
        job_id=job.id,
        commit=False,
    )
    db.flush()
    return version
