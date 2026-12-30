"""
Asynchronous document ingestion jobs (P12-02, P12-03; ADR-071).

WHY THE UPLOAD ENDPOINT MUST NOT DO THE WORK

Conversion, table extraction and OCR are unbounded in a way HTTP is not: a
200-page scanned PDF can occupy a worker for minutes. Doing that inside the
request means the client's timeout decides whether the document is ingested,
and a retry starts the whole thing again. So the endpoint persists the
original, records a job, enqueues it, and returns 202 with a durable id.

REUSES THE CANONICAL JOB MODEL

`SyncJob` (Phase 10) with `job_type=DOCUMENT_INGESTION`. A second job system
would be the duplicate domain ADR-068 just removed.

FAILURE RECOVERY (P12-03)

    QUEUED -> RUNNING -> SUCCEEDED
                      -> RETRYING -> RUNNING -> ...
                      -> FAILED            (attempts exhausted)

`RETRYING` is distinct from `FAILED`: it says a retry is scheduled, so an
operator can tell work that is still moving from work that has stopped.

**A job stuck in RUNNING is detectable.** `started_at` plus a lease horizon
makes a crashed worker's job reclaimable — without it, a worker killed
mid-conversion leaves a row that looks busy forever and nothing ever
notices.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.sync_job import SyncJob
from app.services import stage_events
from app.services.audit import record_audit_log

MAX_ATTEMPTS = 3
# A RUNNING job older than this is presumed abandoned by a dead worker.
# Generous relative to conversion time so a slow-but-alive job is not
# reclaimed out from under itself.
LEASE_SECONDS = 900


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ingestion_idempotency_key(*, owner_user_id: UUID, source_id: UUID, source_hash: str,
                              idempotency_key: str | None = None) -> str:
    """Stable idempotency scope per owner and source, without exposing keys in database indexes."""
    material = f"request:{idempotency_key}" if idempotency_key else f"content:{source_hash}"
    digest = hashlib.sha256(f"{owner_user_id}:{source_id}:{material}".encode()).hexdigest()
    return f"ingest:{digest}"


def find_existing_ingestion_job(db: Session, *, organization_id: UUID, owner_user_id: UUID,
                                source_id: UUID, source_hash: str,
                                idempotency_key: str | None = None) -> SyncJob | None:
    key = ingestion_idempotency_key(owner_user_id=owner_user_id, source_id=source_id,
                                    source_hash=source_hash, idempotency_key=idempotency_key)
    existing = db.execute(select(SyncJob).where(
        SyncJob.organization_id == organization_id, SyncJob.owner_user_id == owner_user_id,
        SyncJob.idempotency_key == key,
    )).scalar_one_or_none()
    if existing is not None:
        return existing
    # Compatibility lookup for pre-owner-scoped upload jobs. Restrict it to
    # this owner and source so an old organization key cannot cross users.
    legacy_key = idempotency_key or f"ingest:{organization_id}:{source_hash}"
    return db.execute(select(SyncJob).join(Document, Document.id == SyncJob.document_id).where(
        SyncJob.organization_id == organization_id, SyncJob.owner_user_id == owner_user_id,
        SyncJob.idempotency_key == legacy_key, Document.source_id == source_id,
    ).order_by(SyncJob.created_at).limit(1)).scalars().first()


def create_ingestion_job(
    db: Session, *, organization_id: UUID, site_id: UUID | None, source_id: UUID,
    document_id: UUID, conversion_id: UUID, source_hash: str, actor_user_id: UUID | None,
    owner_user_id: UUID | None = None, idempotency_key: str | None = None, ocr_languages: str = "eng",
    enable_ocr: bool = True, is_initial: bool = False,
) -> tuple[SyncJob, bool]:
    """Returns the existing owner-scoped job or creates one durable ingestion job."""
    owner = owner_user_id or actor_user_id
    if owner is None:
        raise ValueError("An owner user is required for document ingestion.")
    key = ingestion_idempotency_key(owner_user_id=owner, source_id=source_id,
                                    source_hash=source_hash, idempotency_key=idempotency_key)
    existing = db.execute(select(SyncJob).where(
        SyncJob.organization_id == organization_id, SyncJob.owner_user_id == owner,
        SyncJob.idempotency_key == key,
    )).scalar_one_or_none()
    if existing is not None:
        return existing, False

    job = SyncJob(
        organization_id=organization_id,
        owner_user_id=owner,
        site_id=site_id,
        document_id=document_id,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.QUEUED,
        payload={
            "document_id": str(document_id),
            "conversion_id": str(conversion_id),
            "source_id": str(source_id),
            "owner_user_id": str(owner),
            "source_hash": source_hash,
            "ocr_languages": ocr_languages,
            "enable_ocr": enable_ocr,
        },
        idempotency_key=key,
    )
    db.add(job)
    db.flush()
    if is_initial:
        # Only an upload ran the upload and security steps; a reprocess job re-reads the kept original.
        stage_events.record_received(db, job=job)
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="document_ingestion.queued", resource_type="sync_job", resource_id=job.id,
        new_value={"document_id": str(document_id), "owner_user_id": str(owner)},
    )
    db.commit()
    db.refresh(job)
    return job, True

def claim(db: Session, *, job_id: UUID) -> SyncJob | None:
    """Marks a job RUNNING and increments attempts.

    Returns None if the job is already terminal, so a duplicate queue
    delivery cannot re-run finished work."""
    job = db.get(SyncJob, job_id)
    if job is None:
        return None
    if job.status in (SyncJobStatus.SUCCEEDED, SyncJobStatus.CANCELLED):
        return None
    job.status = SyncJobStatus.RUNNING
    job.attempts += 1
    job.started_at = _now()
    stage_events.reset_run(db, job_id=job.id)
    db.commit()
    db.refresh(job)
    return job


def succeed(db: Session, *, job: SyncJob, result: dict | None = None) -> SyncJob:
    job.status = SyncJobStatus.SUCCEEDED
    job.completed_at = _now()
    job.error_message = None
    if result:
        payload = dict(job.payload or {})
        payload["result"] = result
        job.payload = payload
    db.commit()
    db.refresh(job)
    return job


def fail(db: Session, *, job: SyncJob, error: str, retryable: bool = True) -> SyncJob:
    """RETRYING while attempts remain and the error is retryable; otherwise
    FAILED.

    A permanent error (unsupported format, malformed file) is NOT retried:
    re-running the same converter over the same bytes cannot produce a
    different outcome, and pretending otherwise burns three attempts before
    telling the operator something they could have known immediately."""
    job.error_message = error[:1000]
    if retryable and job.attempts < MAX_ATTEMPTS:
        job.status = SyncJobStatus.RETRYING
        job.completed_at = None
    else:
        job.status = SyncJobStatus.FAILED
        job.completed_at = _now()
    stage_events.fail_active(db, job_id=job.id, error=job.error_message)
    db.commit()
    db.refresh(job)
    return job


def reclaim_stalled(db: Session, *, organization_id: UUID | None = None) -> list[SyncJob]:
    """Finds RUNNING jobs whose lease has expired and moves them on.

    This is what makes "no job silently stays RUNNING forever" true rather
    than aspirational. A worker killed mid-conversion leaves a RUNNING row
    that nothing would otherwise revisit."""
    horizon = _now() - timedelta(seconds=LEASE_SECONDS)
    query = select(SyncJob).where(
        SyncJob.job_type == SyncJobType.DOCUMENT_INGESTION,
        SyncJob.status == SyncJobStatus.RUNNING,
        SyncJob.started_at.is_not(None),
        SyncJob.started_at < horizon,
    )
    if organization_id:
        query = query.where(SyncJob.organization_id == organization_id)

    reclaimed: list[SyncJob] = []
    for job in db.execute(query).scalars().all():
        fail(db, job=job, error="Worker lease expired; job presumed abandoned.", retryable=True)
        reclaimed.append(job)
    return reclaimed


def get_job(db: Session, *, job_id: UUID, organization_id: UUID, user_id: UUID | None,
            can_access_all: bool = False) -> SyncJob | None:
    conditions = [SyncJob.id == job_id, SyncJob.organization_id == organization_id]
    if not can_access_all:
        conditions.append(SyncJob.owner_user_id == user_id)
    return db.execute(select(SyncJob).where(*conditions)).scalar_one_or_none()

# P14-CORRECTION-001 (Phase 15): manual retry. Model A — same job_id,
# attempts keeps counting from wherever automatic retry left off; no new
# job row. This is the only model consistent with the existing schema
# (SyncJob.attempts, MAX_ATTEMPTS, the QUEUED->RUNNING->...->FAILED state
# machine already documented at the top of this file) — a second job row
# per retry would fork job history and break the 1:1 idempotency_key
# relationship the rest of this file depends on. See
# docs/phase15/ADR-MANUAL-RETRY.md.
RETRY_ELIGIBLE_STATES = (SyncJobStatus.FAILED, SyncJobStatus.DEAD_LETTER)


class RetryNotEligible(Exception):
    """Raised when the job is not in a state that can be retried."""

    def __init__(self, current_status: SyncJobStatus) -> None:
        self.current_status = current_status
        super().__init__(f"job is {current_status.value}, not retryable")


def retry_job(
    db: Session, *, job_id: UUID, organization_id: UUID, actor_user_id: UUID | None,
    can_access_all: bool = False
) -> tuple[SyncJob, bool]:
    """Manually retry a failed job. Returns (job, dispatched).

    The default lookup requires the job owner and organization. The optional
    administrative scope is a service-level capability: any caller using it
    must authorize that access separately. Ordinary document ingestion
    endpoints always use the owner-scoped default.

    Idempotency: only a job in RETRY_ELIGIBLE_STATES is transitioned and
    (re-)dispatched. A second, third, Nth call against a job that has
    already moved to QUEUED/RUNNING/RETRYING/SUCCEEDED by the first call
    returns `dispatched=False` and the job as it currently stands —
    it does not re-enqueue a second Celery execution. This is the same
    guarantee `create_url_ingestion_job`'s idempotency_key gives the
    initial submission, applied to the retry action itself.
    """
    job = get_job(db, job_id=job_id, organization_id=organization_id,
                  user_id=actor_user_id, can_access_all=can_access_all)
    if job is None:
        return None, False  # caller maps this to 404

    if job.status not in RETRY_ELIGIBLE_STATES:
        raise RetryNotEligible(job.status)

    job.status = SyncJobStatus.QUEUED
    # error_message is deliberately NOT cleared here: the mandate requires
    # the dashboard to keep showing "original failure" alongside the retry
    # in progress. It is overwritten naturally by the next real outcome —
    # succeed() on success, fail() with the new error text if it fails
    # again — never blanked out just because a retry was requested.
    job.started_at = None
    job.completed_at = None
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="ingestion_job.manual_retry", resource_type="sync_job",
        resource_id=job.id, new_value={"attempts_before_retry": job.attempts},
    )
    db.commit()
    db.refresh(job)
    return job, True


def run_ingestion_job(
    db: Session, *, job_id: UUID, organization_id: UUID | None = None
) -> dict:
    """The ingestion job body, as a plain function taking a session.

    The Celery task is a thin wrapper around this. Separating them matters
    for more than tidiness: a task that opens its own session cannot be
    driven by a caller that already has one, which makes the real chain
    untestable without a live broker and a committed database. Keeping the
    body session-agnostic lets tests exercise the actual transitions and
    persistence.

    Returns a result dict; never raises for expected failures, because the
    caller's job is to record the outcome, not to distinguish exceptions.
    """
    from app.ingestion.converter import ConversionStatus
    from app.services import ingestion_service

    if organization_id is not None:
        # An explicit tenant assertion. The worker itself does not need it
        # (the job row carries its own organization), but a caller that
        # knows the tenant should be able to state it - and a mismatch then
        # becomes a refusal rather than silent cross-tenant execution.
        job_scope = db.execute(select(SyncJob).where(
            SyncJob.id == job_id, SyncJob.organization_id == organization_id,
        )).scalar_one_or_none()
        if job_scope is None:
            return {"status": "skipped", "reason": "job not found for this organization"}
        scoped = get_job(
            db, job_id=job_id, organization_id=organization_id, user_id=job_scope.owner_user_id,
        )
        if scoped is None:
            return {"status": "skipped", "reason": "job not found for this organization"}

    job = claim(db, job_id=job_id)
    if job is None:
        return {"status": "skipped", "reason": "job already terminal or missing"}

    schedule_id = (job.payload or {}).get("refresh_schedule_id")
    if schedule_id:
        from app.models.knowledge_web_search import KnowledgeRefreshSchedule
        try:
            schedule_uuid = UUID(str(schedule_id))
        except (TypeError, ValueError):
            schedule_uuid = None
        schedule = db.execute(select(KnowledgeRefreshSchedule).where(
            KnowledgeRefreshSchedule.id == schedule_uuid,
            KnowledgeRefreshSchedule.organization_id == job.organization_id,
            KnowledgeRefreshSchedule.owner_user_id == job.owner_user_id,
        )).scalar_one_or_none() if schedule_uuid else None
        expires = schedule.authorization_expires_at if schedule else None
        if schedule is None or schedule.status != "active" or not schedule.auto_process_authorized \
                or expires is None or expires <= _now():
            reason = "Scheduled source processing authorization is no longer active."
            fail(db, job=job, error=reason, retryable=False)
            return {"status": "error", "error": reason, "retryable": False}

    payload = job.payload or {}
    try:
        if payload.get("kind") == "url":
            # URL-kind jobs (POST /documents/ingest-url) never had a
            # document_id at creation time — the whole point is that
            # fetching the URL is what CREATES the document. This branch
            # was missing entirely: every url-kind job fell through to the
            # document_id/conversion_id path below and failed immediately
            # with KeyError('document_id'), retried twice per the task's
            # own retry policy, then failed permanently — confirmed by
            # actually running one end to end against a real worker
            # (Phase 14 forensic pass). fetch_and_ingest_url already
            # existed, fully implemented, just never called from here.
            from app.ingestion.url_source import UrlRejected
            from app.services.url_ingestion_service import fetch_and_ingest_url

            try:
                validation = None
                if "refresh_baseline" in payload:
                    from app.services.source_refresh import validation_request
                    validation = validation_request(
                        payload.get("refresh_baseline", {}),
                        strict_exhaustive=bool(payload.get("strict_exhaustive", True)),
                    )
                    payload = {**payload, "http_validation": validation}
                    job.payload = payload
                    db.commit()
                outcome = fetch_and_ingest_url(
                    db,
                    organization_id=job.organization_id,
                    source_id=UUID(payload["source_id"]),
                    owner_user_id=UUID(payload["owner_user_id"]),
                    url=payload["url"],
                    title=payload.get("title"),
                    language=payload.get("language", "en"),
                    enable_ocr=bool(payload.get("enable_ocr", True)),
                    ocr_languages=str(payload.get("ocr_languages", "eng")),
                    sync_job_id=job.id,
                    etag=validation.get("etag") if validation else None,
                    last_modified=validation.get("last_modified") if validation else None,
                    force_unconditional=validation["force_unconditional"] if validation else True,
                    validation_count=validation.get("validation_count") if validation else None,
                )
            except UrlRejected as exc:
                # Permanent, not retryable: a blocked target is blocked
                # identically on every retry (see fetch_and_ingest_url's
                # own docstring) — retrying would turn a policy rejection
                # into a slow internal port scan.
                if "refresh_baseline" in (job.payload or {}):
                    payload = dict(job.payload or {})
                    payload["refresh_check"] = {
                        "state": exc.state, "http_status": exc.status_code,
                        "error": str(exc)[:500],
                    }
                    job.payload = payload
                fail(db, job=job, error=f"UrlRejected: {exc}", retryable=exc.retryable)
                return {"status": "error", "error": f"UrlRejected: {exc}"}
        else:
            outcome = ingestion_service.process_pending_conversion(
                db,
                organization_id=job.organization_id,
                document_id=UUID(payload["document_id"]),
                conversion_id=UUID(payload["conversion_id"]),
                enable_ocr=bool(payload.get("enable_ocr", True)),
                ocr_languages=str(payload.get("ocr_languages", "eng")),
                providers=payload.get("providers") or None,
                sync_job_id=job.id,
            )
    except Exception as exc:  # noqa: BLE001
        # Unexpected exceptions are treated as transient: the bytes are
        # retained, so a retry is cheap and may well succeed.
        fail(db, job=job, error=f"{type(exc).__name__}: {exc}", retryable=True)
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}

    permanent = {
        ConversionStatus.UNSUPPORTED.value,
        ConversionStatus.FAILED.value,
        ConversionStatus.EMPTY.value,
    }
    if outcome["conversion_status"] in permanent:
        # THE JOB SUCCEEDED; THE CONVERSION DID NOT. Those are different
        # facts and collapsing them loses information in both directions:
        #
        #   - marking the job FAILED invites an operator to retry work that
        #     cannot succeed (the same converter over the same bytes gives
        #     the same answer), and
        #   - it hides that the pipeline is healthy and did exactly what it
        #     was asked to do.
        #
        # The verdict lives in `conversion_status`, which is where a caller
        # asking "can this document be used?" should look. Job FAILED is
        # reserved for execution failures - exceptions, timeouts, a dead
        # worker - where a retry genuinely might help.
        succeed(db, job=job, result=outcome)
        return {"status": "succeeded", **outcome}

    succeed(db, job=job, result=outcome)
    return {"status": "succeeded", **outcome}
