"""Processing progress and telemetry (master prompt section 11).

Builds the full progress snapshot required by section 11 -- source-level
counts (registered, selected, prepared, awaiting, processing, succeeded,
failed, duplicate, previously processed, newly discovered, updated,
requiring review, excluded, retracted, awaiting integrity verification,
evidence-eligible, excluded from evidence, restricted use), task-level counts,
current stage, percentage, elapsed time, ETA (measured rate or ``None`` ->
unknown), estimated completion time, processing speed, current provider and
model, retry activity and last successful checkpoint -- and persists events
so a reconnecting client can replay what it missed and recover current state.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import DocumentConversionStatus, DocumentExtractionStatus
from app.models.processing_plan import ProcessingPlan
from app.models.processing_telemetry import ProcessingProgressEvent
from app.models.publication_integrity import (
    PublicationIntegrityStatus as IntegrityStatus,
    is_retracted,
    requires_review,
)
from app.models.source import Source
from app.services import processing_plan_service as plan_service
from app.services.source_preparation_service import (
    READINESS_EXCLUDED,
    READINESS_FAILED,
    READINESS_PENDING,
    READINESS_READY,
    source_readiness_state,
)

UNKNOWN_ETA = "unknown"

# Task statuses that count as completed work.
_DONE_TASK_STATUSES = ("succeeded", "skipped")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _value(member):  # noqa: ANN001
    return getattr(member, "value", member)


def _document_states(db: Session, *, organization_id: uuid.UUID, source_ids: list) -> dict:
    """Per-source document processing state: processing / extracted / content hashes."""
    if not source_ids:
        return {}
    rows = db.execute(
        select(Document.source_id, Document.extraction_status, Document.content_hash,
               DocumentConversion.conversion_status)
        .outerjoin(DocumentConversion, and_(DocumentConversion.document_id == Document.id,
                                             DocumentConversion.is_current))
        .where(Document.organization_id == organization_id, Document.source_id.in_(source_ids))
    ).all()
    states: dict = {}
    for source_id, extraction_status, content_hash, conversion_status in rows:
        state = states.setdefault(source_id, {"processing": False, "extracted": False, "hashes": set()})
        extraction = _value(extraction_status)
        conversion = _value(conversion_status)
        if conversion == DocumentConversionStatus.PENDING.value or extraction in (
            DocumentExtractionStatus.PENDING.value, DocumentExtractionStatus.EXTRACTING.value,
        ):
            state["processing"] = True
        if extraction == DocumentExtractionStatus.EXTRACTED.value:
            state["extracted"] = True
        if content_hash:
            state["hashes"].add(content_hash)
    return states


def _duplicate_hashes(db: Session, *, organization_id: uuid.UUID) -> set:
    rows = db.execute(
        select(Document.content_hash)
        .where(Document.organization_id == organization_id, Document.content_hash.isnot(None))
        .group_by(Document.content_hash)
        .having(func.count() > 1)
    ).scalars().all()
    return set(rows)


def _current_provider_model(db: Session, *, organization_id: uuid.UUID,
                            plan: ProcessingPlan | None) -> tuple[str | None, str | None]:
    from app.models.ai_center import AIJob
    from app.models.ai_execution import AIExecution

    job_id = None
    if plan is not None and plan.job_id:
        job_id = db.execute(
            select(AIJob.id).where(AIJob.organization_id == organization_id, AIJob.job_key == plan.job_id)
        ).scalar_one_or_none()
    order = (AIExecution.started_at.desc().nullslast(), AIExecution.created_at.desc())
    stmt = select(AIExecution.provider, AIExecution.model).where(AIExecution.organization_id == organization_id)
    if job_id is not None:
        stmt = stmt.where(AIExecution.ai_job_id == job_id)
    row = db.execute(stmt.order_by(*order).limit(1)).first()
    if row is None and job_id is not None:
        row = db.execute(
            select(AIExecution.provider, AIExecution.model)
            .where(AIExecution.organization_id == organization_id)
            .order_by(*order).limit(1)
        ).first()
    if row is None:
        return None, None
    return row[0], row[1]


def compute_snapshot(db: Session, *, organization_id: uuid.UUID, plan: ProcessingPlan | None = None,
                     now: datetime | None = None) -> dict:
    """Build the section-11 progress snapshot for a tenant (optionally one plan)."""
    now = _as_utc(now) or _now()

    all_sources = list(db.execute(
        select(Source).where(Source.organization_id == organization_id, Source.archived_at.is_(None))
    ).scalars().all())
    total_registered = len(all_sources)

    if plan is not None and plan.selected_source_ids:
        ids = {str(s) for s in plan.selected_source_ids}
        selected = [s for s in all_sources if str(s.id) in ids]
        missing = ids - {str(s.id) for s in selected}
        if missing:
            extra = db.execute(select(Source).where(
                Source.organization_id == organization_id,
                Source.id.in_([uuid.UUID(i) for i in missing]),
            )).scalars().all()
            selected.extend(extra)
    else:
        selected = all_sources

    selected_ids = [s.id for s in selected]
    doc_states = _document_states(db, organization_id=organization_id, source_ids=selected_ids)
    dup_hashes = _duplicate_hashes(db, organization_id=organization_id)
    run_started_at = _as_utc(plan.created_at) if plan is not None else None

    prepared = awaiting = processing = succeeded = failed = 0
    duplicate = previously_processed = newly_discovered = updated = 0
    requiring_review = excluded = retracted = awaiting_integrity = 0
    eligible = excluded_from_evidence = restricted_use = 0

    for source in selected:
        readiness = source_readiness_state(source)
        status = source.publication_integrity_status
        state = doc_states.get(source.id, {"processing": False, "extracted": False, "hashes": set()})

        if readiness == READINESS_READY:
            prepared += 1
        elif readiness == READINESS_FAILED:
            failed += 1
        elif readiness == READINESS_EXCLUDED:
            excluded += 1
        elif readiness == READINESS_PENDING:
            awaiting += 1

        if state["processing"]:
            processing += 1
        if state["extracted"] and readiness != READINESS_FAILED:
            succeeded += 1
        if state["hashes"] & dup_hashes:
            duplicate += 1

        created = _as_utc(source.created_at)
        modified = _as_utc(source.updated_at)
        if run_started_at is not None:
            if created is not None and created >= run_started_at:
                newly_discovered += 1
            elif state["extracted"]:
                previously_processed += 1
            if modified is not None and created is not None and modified > created and modified >= run_started_at:
                updated += 1
        elif state["extracted"]:
            previously_processed += 1

        if (source.review_status or "not_reviewed") != "not_reviewed" or requires_review(status):
            requiring_review += 1
        if is_retracted(status):
            retracted += 1
        if status == IntegrityStatus.VERIFICATION_PENDING.value:
            awaiting_integrity += 1
        if source.scientific_evidence_eligible:
            eligible += 1
        else:
            excluded_from_evidence += 1
        if source.restricted_contextual_use or source.restricted_methodological_use:
            restricted_use += 1

    tasks = plan_service.plan_tasks(db, plan) if plan is not None else []
    total_tasks = len(tasks)
    status_counts: dict[str, int] = {}
    for task in tasks:
        status_counts[task.status] = status_counts.get(task.status, 0) + 1
    completed_tasks = sum(status_counts.get(s, 0) for s in _DONE_TASK_STATUSES)
    pending_tasks = status_counts.get("pending", 0)
    running_tasks = status_counts.get("running", 0)
    failed_tasks = status_counts.get("failed", 0)
    needs_review_tasks = status_counts.get("needs_review", 0)

    current_stage = None
    running = [t for t in tasks if t.status == "running"]
    if running:
        current_stage = running[0].stage
    elif tasks:
        pending = [t for t in tasks if t.status == "pending"]
        if pending:
            current_stage = pending[0].stage
        else:
            finished = [t for t in tasks if t.status in _DONE_TASK_STATUSES and t.finished_at]
            if finished:
                current_stage = max(finished, key=lambda t: t.finished_at).stage

    if total_tasks:
        units_total, units_done = total_tasks, completed_tasks
        percent_complete = round(100.0 * units_done / units_total, 2)
    elif selected:
        units_total = len(selected)
        units_done = prepared + excluded + failed
        percent_complete = round(100.0 * units_done / units_total, 2)
    else:
        units_total = units_done = 0
        percent_complete = 0.0

    started = _as_utc(plan.created_at) if plan is not None else None
    if started is None and tasks:
        starts = [_as_utc(t.started_at) for t in tasks if t.started_at]
        if starts:
            started = min(starts)
    elapsed_seconds = round(max((now - started).total_seconds(), 0.0), 3) if started is not None else None

    eta_seconds = None
    processing_speed = None
    if units_total and units_done and elapsed_seconds and elapsed_seconds > 0:
        processing_speed = round(units_done / elapsed_seconds, 6)
        # A slow plan's display rate can round to zero even after progress.
        eta_seconds = round((units_total - units_done) * elapsed_seconds / units_done, 3)
    estimated_completion_time = (
        _iso(now + timedelta(seconds=eta_seconds)) if eta_seconds is not None else None
    )

    current_provider, current_model = _current_provider_model(
        db, organization_id=organization_id, plan=plan)

    retry_activity = {
        "retrying_tasks": sum(
            1 for t in tasks if t.status in ("pending", "running") and (t.attempts or 0) > 0),
        "tasks_with_retries": sum(1 for t in tasks if (t.attempts or 0) > 0),
        "total_attempts": sum(int(t.attempts or 0) for t in tasks),
    }

    done_with_checkpoint = sorted(
        [t for t in tasks if t.status in _DONE_TASK_STATUSES and t.checkpoint_ref],
        key=lambda t: t.finished_at or t.created_at,
    )
    last_checkpoint = done_with_checkpoint[-1].checkpoint_ref if done_with_checkpoint else None
    if last_checkpoint is None and plan is not None and plan.checkpoint_refs:
        last_checkpoint = plan.checkpoint_refs[-1]

    return {
        "organization_id": str(organization_id),
        "plan_id": str(plan.id) if plan is not None else None,
        "plan_status": plan.execution_status if plan is not None else None,
        "generated_at": _iso(now),
        "total_registered_sources": total_registered,
        "selected_sources": len(selected),
        "prepared_sources": prepared,
        "sources_awaiting_processing": awaiting,
        "sources_processing": processing,
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "duplicate_sources": duplicate,
        "previously_processed_sources": previously_processed,
        "newly_discovered_sources": newly_discovered,
        "updated_sources": updated,
        "sources_requiring_review": requiring_review,
        "excluded_sources": excluded,
        "retracted_publications": retracted,
        "publications_awaiting_integrity_verification": awaiting_integrity,
        "sources_eligible_for_evidence": eligible,
        "sources_excluded_from_evidence": excluded_from_evidence,
        "sources_restricted_use": restricted_use,
        "total_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "pending_tasks": pending_tasks,
        "running_tasks": running_tasks,
        "failed_tasks": failed_tasks,
        "needs_review_tasks": needs_review_tasks,
        "current_stage": current_stage,
        "percent_complete": percent_complete,
        "elapsed_seconds": elapsed_seconds,
        "eta_seconds": eta_seconds,
        "eta_known": eta_seconds is not None,
        "eta_display": f"{eta_seconds:.1f}s" if eta_seconds is not None else UNKNOWN_ETA,
        "estimated_completion_time": estimated_completion_time,
        "processing_speed": processing_speed,
        "current_provider": current_provider,
        "current_model": current_model,
        "retry_activity": retry_activity,
        "last_successful_checkpoint": last_checkpoint,
    }


def record_event(db: Session, *, organization_id: uuid.UUID, plan_id: uuid.UUID | None = None,
                 event_type: str = "progress", payload: dict | None = None,
                 commit: bool = True) -> ProcessingProgressEvent:
    event = ProcessingProgressEvent(
        organization_id=organization_id, plan_id=plan_id, event_type=event_type,
        payload=dict(payload or {}),
    )
    db.add(event)
    db.flush()
    if commit:
        db.commit()
        db.refresh(event)
    return event


def list_events(db: Session, *, organization_id: uuid.UUID, plan_id: uuid.UUID | None = None,
                after_sequence: int = 0, limit: int = 200) -> list[ProcessingProgressEvent]:
    stmt = select(ProcessingProgressEvent).where(
        ProcessingProgressEvent.organization_id == organization_id,
        ProcessingProgressEvent.sequence > after_sequence,
    )
    if plan_id is not None:
        stmt = stmt.where(ProcessingProgressEvent.plan_id == plan_id)
    return list(db.execute(
        stmt.order_by(ProcessingProgressEvent.sequence.asc()).limit(limit)
    ).scalars().all())


def serialize_event(event: ProcessingProgressEvent) -> dict:
    return {
        "sequence": event.sequence,
        "event_type": event.event_type,
        "payload": event.payload,
        "created_at": _iso(event.created_at),
    }


# Fields derived from the wall clock: they change every call without the
# processing state changing, so they are excluded from the change signature.
_VOLATILE_KEYS = frozenset({
    "generated_at", "elapsed_seconds", "eta_seconds", "eta_known", "eta_display",
    "estimated_completion_time", "processing_speed",
})


def _fingerprint(snapshot: dict) -> dict:
    return {k: v for k, v in snapshot.items() if k != "generated_at"}


def _state_signature(snapshot: dict) -> dict:
    return {k: v for k, v in snapshot.items() if k not in _VOLATILE_KEYS}


def record_snapshot_if_changed(db: Session, *, organization_id: uuid.UUID,
                               plan: ProcessingPlan | None = None, now: datetime | None = None,
                               commit: bool = True) -> tuple[ProcessingProgressEvent | None, dict]:
    """Persist a snapshot event only when the state actually changed."""
    snapshot = compute_snapshot(db, organization_id=organization_id, plan=plan, now=now)
    fingerprint = _fingerprint(snapshot)
    stmt = select(ProcessingProgressEvent).where(ProcessingProgressEvent.organization_id == organization_id)
    if plan is not None:
        stmt = stmt.where(ProcessingProgressEvent.plan_id == plan.id)
    else:
        stmt = stmt.where(ProcessingProgressEvent.plan_id.is_(None))
    last = db.execute(stmt.order_by(ProcessingProgressEvent.sequence.desc()).limit(1)).scalar_one_or_none()
    if last is not None and _state_signature(last.payload) == _state_signature(snapshot):
        return None, snapshot
    event = record_event(db, organization_id=organization_id,
                         plan_id=plan.id if plan is not None else None,
                         payload=fingerprint, commit=commit)
    return event, snapshot


def format_terminal(snapshot: dict) -> str:
    """One-line terminal progress report for long-running engineering operations."""
    eta = snapshot.get("eta_seconds")
    eta_text = f"{eta:.1f}s" if isinstance(eta, (int, float)) else UNKNOWN_ETA
    speed = snapshot.get("processing_speed")
    speed_text = f"{speed:.3f}/s" if isinstance(speed, (int, float)) else UNKNOWN_ETA
    retry = snapshot.get("retry_activity") or {}
    return (
        f"[AIOL processing] {snapshot.get('percent_complete', 0):.2f}% | "
        f"sources {snapshot.get('prepared_sources', 0)}/{snapshot.get('selected_sources', 0)} prepared, "
        f"{snapshot.get('sources_processing', 0)} processing, "
        f"{snapshot.get('sources_failed', 0)} failed | "
        f"tasks {snapshot.get('completed_tasks', 0)}/{snapshot.get('total_tasks', 0)} | "
        f"stage={snapshot.get('current_stage') or '-'} | "
        f"elapsed={snapshot.get('elapsed_seconds')}s | ETA={eta_text} | speed={speed_text} | "
        f"model={snapshot.get('current_provider') or '-'}/{snapshot.get('current_model') or '-'} | "
        f"retrying={retry.get('retrying_tasks', 0)} | "
        f"checkpoint={snapshot.get('last_successful_checkpoint') or '-'}"
    )