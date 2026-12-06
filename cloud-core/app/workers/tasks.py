"""
Celery task definitions.

`execute_research_task_job` is a thin wrapper: it opens its own DB
session (a Celery worker is a separate process with no FastAPI request
to hang a `get_db` dependency off of, so it uses `SessionLocal`
directly — the same session factory `get_db` itself uses) and delegates
the actual work to `research_task_service.execute_research_task`, which
has no Celery dependency of its own and is exercised directly by tests
(see tests/test_research_execution.py) without needing a broker or
worker process at all.
"""

import logging
from uuid import UUID

from app.db.session import SessionLocal
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="research.execute_task")
def execute_research_task_job(task_id: str, organization_id: str) -> None:
    from app.services.research_task_service import execute_research_task

    db = SessionLocal()
    try:
        execute_research_task(
            db,
            task_id=UUID(task_id),
            organization_id=UUID(organization_id),
            actor_user_id=None,
        )
    finally:
        db.close()


@celery_app.task(
    name="documents.ingest",
    bind=True,
    max_retries=2,
    default_retry_delay=5,
)
def ingest_document_job(self, job_id: str) -> dict:  # noqa: ANN001
    """Thin Celery wrapper over `ingestion_job_service.run_ingestion_job`.

    The body lives in the service, not here, so the real chain is testable
    without a live broker: a task that owns its session cannot be driven by
    a caller that already has one. This wrapper adds exactly two things —
    a database session and Celery's retry scheduling.
    """
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.models.enums import SyncJobStatus
    from app.models.sync_job import SyncJob
    from app.services import ingestion_job_service

    with SessionLocal() as db:
        result = ingestion_job_service.run_ingestion_job(db, job_id=UUID(job_id))

        # Re-read the state the service recorded; RETRYING means it wants
        # another attempt, which only Celery can schedule.
        job = db.get(SyncJob, UUID(job_id))
        if job is not None and job.status == SyncJobStatus.RETRYING:
            raise self.retry(exc=RuntimeError(job.error_message or "ingestion retry"))
        return result


@celery_app.task(name="documents.reclaim_stalled")
def reclaim_stalled_ingestions() -> dict:
    """Periodic sweep so a job cannot sit in RUNNING forever (P12-03): a RUNNING ingestion job past its lease
    (ingestion_job_service.LEASE_SECONDS) is failed as retryable, and fail() closes its active stage rows
    (V5-processing-stale-sweeper). Runs from Celery beat."""
    from app.db.session import SessionLocal
    from app.services import ingestion_job_service

    with SessionLocal() as db:
        reclaimed = ingestion_job_service.reclaim_stalled(db)
        return {"reclaimed": [str(j.id) for j in reclaimed]}


@celery_app.task(name="visibility.execute_run", bind=True, max_retries=2, default_retry_delay=5)
def execute_visibility_run(self, run_id: str) -> dict:  # noqa: ANN001
    """Thin wrapper over `visibility_run_service.execute_run` (P12-18 §9).

    The body lives in the service so the real chain is testable without a
    live broker — the same separation that made the ingestion path
    verifiable (ADR-073).
    """
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.services import visibility_run_service

    with SessionLocal() as db:
        return visibility_run_service.execute_run(db, run_id=UUID(run_id))


@celery_app.task(name="ai_executions.reclaim_stale")
def reclaim_stale_ai_executions(older_than_seconds: int | None = None) -> dict:
    """Phase 17: RUNNING executions whose worker died become ABANDONED
    (outcome and cost unknown) — never SUCCEEDED, never a fabricated result."""
    from app.core.config import settings
    from app.db.session import SessionLocal
    from app.services import ai_execution_service

    db = SessionLocal()
    try:
        count = ai_execution_service.reclaim_stale_executions(
            db, older_than_seconds=older_than_seconds or settings.AI_EXECUTION_STALE_SECONDS)
        return {"reclaimed": count}
    finally:
        db.close()


@celery_app.task(name="background.policy_check")
def check_task_eligibility(organization_id: str, task_type: str) -> dict:
    """Standalone check: returns whether a tenant's policy allows a task type.
    Workers that process background tasks MUST call this before selecting any resource.
    Returning allowed=False means no connected account may be used."""
    from uuid import UUID
    from app.services.background_policy_service import check_background_policy
    db = SessionLocal()
    try:
        decision = check_background_policy(db, organization_id=UUID(organization_id), task_type=task_type)
        return {"allowed": decision.allowed, "reason": decision.reason,
                "allowed_account_ids": [str(i) for i in decision.allowed_account_ids],
                "routing_mode": decision.routing_mode, "max_cost_per_run": decision.max_cost_per_run}
    finally:
        db.close()


@celery_app.task(name="ai_center.run_job")
def run_ai_job(job_id: str) -> dict:
    """AI Center: process an AI job's pending items with checkpoint/handoff switching."""
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.models.ai_center import AIJob
    from app.services import ai_job_service

    db = SessionLocal()
    try:
        job = db.get(AIJob, UUID(job_id))
        if job is None or job.status not in ("queued", "paused", "blocked"):
            return {"skipped": True}
        return ai_job_service.run_job(db, job)
    finally:
        db.close()


@celery_app.task(name="ai_center.recover_jobs")
def recover_ai_jobs() -> dict:
    """ADR-131: re-queue AI jobs whose worker died or whose provider limit has reset."""
    from app.services import ai_job_service

    db = SessionLocal()
    try:
        out = ai_job_service.recover_jobs(db)
    finally:
        db.close()
    for job_id in out["requeued"]:
        run_ai_job.delay(str(job_id))
    return {**out, "requeued": [str(i) for i in out["requeued"]]}


@celery_app.task(name="synthesis.advance")
def advance_synthesis_run(run_id: str) -> dict:
    """v4 (ADR-124): drive a synthesis run through its stages and audit. Re-delivery is safe: finished
    stages are skipped and finished job items are never re-run."""
    from uuid import UUID

    from app.models.synthesis import SynthesisRun
    from app.services import synthesis_service

    db = SessionLocal()
    try:
        run = db.get(SynthesisRun, UUID(run_id))
        if run is None:
            return {"skipped": True}
        run = synthesis_service.advance(db, run)
        return {"status": run.status}
    finally:
        db.close()


@celery_app.task(name="workspace.execute_command")
def execute_workspace_command(command_id: str, version: int) -> dict:
    """v4 (ADR-125): execute one version of a workspace command. The command row, not this task, is the
    record of what happened; closing the browser does not touch it."""
    from uuid import UUID

    from app.services import workspace_service

    db = SessionLocal()
    try:
        return workspace_service.execute(db, command_id=UUID(command_id), version=version)
    finally:
        db.close()


@celery_app.task(name="chat.run_research_request")
def run_chat_research_request(request_id: str, organization_id: str) -> dict:
    """§13.6 steps 5-9 (ADR-130): carry out an approved chat research request. The request row, not
    this task, is the record of what happened — a worker that dies leaves the request `running` and
    the next approval is unaffected."""
    from uuid import UUID

    from app.services import chat_research_service

    db = SessionLocal()
    try:
        req = chat_research_service.run_by_id(
            db, request_id=UUID(request_id), organization_id=UUID(organization_id))
        return {"state": req.state, "sources_added": req.sources_added} if req else {"skipped": True}
    finally:
        db.close()


@celery_app.task(name="chat.recover_research_requests")
def recover_chat_research_requests() -> dict[str, int]:
    """Redispatch approved or expired chat research work from durable request state."""
    from app.services import chat_research_service

    with SessionLocal() as db:
        requests = chat_research_service.recover_requests(db)

    dispatched = failed = 0
    for request_id, organization_id in requests:
        try:
            run_chat_research_request.delay(str(request_id), str(organization_id))
            dispatched += 1
        except Exception:  # noqa: BLE001 - the durable timestamp makes the next sweep retry safely
            failed += 1
            logger.exception("Could not redispatch chat research request %s", request_id)
    return {"dispatched": dispatched, "enqueue_failed": failed}


@celery_app.task(name="chat.purge_expired_conversations")
def purge_expired_chat_conversations() -> dict[str, int]:
    from app.services.chat_deletion_service import purge_expired_conversations

    with SessionLocal() as db:
        return purge_expired_conversations(db)


@celery_app.task(name="knowledge.recover_refreshes")
def recover_knowledge_refreshes() -> dict[str, int]:
    """Advance durable source snapshots after the browser or a dispatcher disappears."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from app.models.ai_center import AIJob
    from app.models.knowledge_refresh import KnowledgeRefresh
    from app.models.synthesis import SynthesisRun
    from app.services import knowledge_refresh_service

    advanced = dispatched = failed = 0
    with SessionLocal() as db:
        rows = db.execute(select(KnowledgeRefresh.id, KnowledgeRefresh.knowledge_object_id,
            KnowledgeRefresh.organization_id, KnowledgeRefresh.owner_user_id).where(
            KnowledgeRefresh.status.in_(("preparing", "extracting", "synthesizing")),
            KnowledgeRefresh.owner_user_id.is_not(None)).order_by(
            KnowledgeRefresh.updated_at).limit(20)).all()
        for refresh_id, topic_id, org_id, owner_id in rows:
            try:
                row, job_ids, run_id = knowledge_refresh_service.advance(db, refresh_id=refresh_id,
                    object_id=topic_id, org=org_id, owner=owner_id)
                advanced += 1
                stale_before = datetime.now(timezone.utc) - timedelta(seconds=90)
                if row.status == "extracting":
                    queued = db.execute(select(AIJob.id).where(AIJob.organization_id == org_id,
                        AIJob.job_key.in_(list((row.extraction_job_keys or {}).values()) or [""]),
                        AIJob.status == "queued", AIJob.updated_at < stale_before)).scalars()
                    job_ids = list(set([*job_ids, *queued]))
                for job_id in job_ids:
                    run_ai_job.delay(str(job_id))
                    dispatched += 1
                run = db.scalar(select(SynthesisRun).where(SynthesisRun.knowledge_refresh_id == refresh_id,
                                                           SynthesisRun.organization_id == org_id))
                if run_id or (run and run.status == "queued" and run.updated_at < stale_before):
                    advance_synthesis_run.delay(str(run_id or run.id))
                    dispatched += 1
            except Exception:  # noqa: BLE001 - next sweep retries the durable checkpoint
                db.rollback()
                failed += 1
                logger.exception("Could not recover knowledge refresh %s", refresh_id)
    return {"advanced": advanced, "dispatched": dispatched, "failed": failed}


@celery_app.task(name="audit_logs.purge_archive")
def purge_expired_audit_archive() -> int:
    from sqlalchemy import delete, func, select

    from app.models.audit_log import ArchivedAuditLog

    with SessionLocal.begin() as db:
        expired = select(ArchivedAuditLog.id).where(
            ArchivedAuditLog.purge_at <= func.now(),
        ).order_by(ArchivedAuditLog.purge_at, ArchivedAuditLog.id).limit(1000).with_for_update(skip_locked=True)
        removed = db.scalars(delete(ArchivedAuditLog).where(
            ArchivedAuditLog.id.in_(expired),
        ).returning(ArchivedAuditLog.id)).all()
        return len(removed)


@celery_app.task(name="devices.purge_expired")
def purge_expired_device_data() -> dict:
    """ADR-138 retention: delete Device Intelligence observations older than DEVICE_OBSERVATION_RETENTION_DAYS
    and challenges that expired or were used more than an hour ago. Returns the counts for the worker log."""
    from app.db.session import SessionLocal
    from app.services import device_intelligence_service

    db = SessionLocal()
    try:
        return device_intelligence_service.purge_expired(db)
    finally:
        db.close()

