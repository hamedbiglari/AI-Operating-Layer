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
        from app.services import knowledge_web_search_service
        knowledge_web_search_service.sync_import_status(db, job_id=UUID(job_id))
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
def execute_visibility_run(self, run_id: str, actor_user_id: str) -> dict:  # noqa: ANN001
    """Thin wrapper over `visibility_run_service.execute_run` (P12-18 §9).

    The body lives in the service so the real chain is testable without a
    live broker — the same separation that made the ingestion path
    verifiable (ADR-073).
    """
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.services import visibility_run_service

    with SessionLocal() as db:
        return visibility_run_service.execute_run(
            db, run_id=UUID(run_id), actor_user_id=UUID(actor_user_id),
        )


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
        try:
            result = ai_job_service.run_job(db, job)
        except Exception:
            if getattr(job, "stage", None) == "component_audit_review":
                try:
                    db.refresh(job)
                    from app.services.knowledge_component_audit_service import apply_semantic_review_result

                    apply_semantic_review_result(db, job=job)
                except Exception:  # noqa: BLE001
                    logging.getLogger(__name__).exception(
                        "Failed to persist semantic-review failure for job %s", job.id,
                    )
            raise
        if getattr(job, "stage", None) == "component_audit_review":
            from app.services.knowledge_component_audit_service import apply_semantic_review_result

            apply_semantic_review_result(db, job=job)
        return result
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


@celery_app.task(name="synthesis.recover_queued")
def recover_queued_synthesis() -> dict[str, int]:
    from app.services import synthesis_service

    with SessionLocal() as db:
        ids = synthesis_service.recover_queued_runs(db)
    failed = 0
    for run_id in ids:
        try:
            advance_synthesis_run.delay(str(run_id))
        except Exception:
            failed += 1
    return {"dispatched": len(ids) - failed, "enqueue_failed": failed}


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
    the recovery sweep records the interruption."""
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
    from app.services import chat_research_service

    with SessionLocal() as db:
        pending = chat_research_service.recover_requests(db)
    failed = 0
    for request_id, tenant in pending:
        try:
            run_chat_research_request.delay(str(request_id), str(tenant))
        except Exception:
            failed += 1  # The next sweep retries after the dispatch cooldown.
    return {"dispatched": len(pending) - failed, "enqueue_failed": failed}


@celery_app.task(name="chat.purge_expired_conversations")
def purge_expired_chat_conversations() -> dict[str, int]:
    from app.services.chat_deletion_service import purge_expired_conversations

    with SessionLocal() as db:
        return purge_expired_conversations(db)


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


@celery_app.task(name="billing.process_wallet_renewals_and_notifications")
def process_wallet_renewals_and_notifications(limit: int = 100) -> dict[str, int]:
    """Create due renewal requests and deliver queued wallet notices by SMTP.

    This task runs from Celery beat. Renewal requests and in-app notices are
    persisted before mail delivery; the database remains the source of truth
    when SMTP is unavailable. Failed email delivery is retried after six hours.
    """
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import or_, select

    from app.models.enums import UserStatus
    from app.models.user import User
    from app.models.wallet_finance import WalletNotification, WalletRenewalPlan
    from app.services import email_delivery, wallet_finance_service

    db = SessionLocal()
    renewal_scopes = 0
    renewal_requests_ready = 0
    renewal_errors = 0
    attempted = sent = failed = 0
    try:
        # The maximum supported reminder window is 30 days; plans outside it
        # cannot need a request yet. Process batches so large deployments do not
        # silently skip later organizations.
        horizon = datetime.now(timezone.utc) + timedelta(days=30)
        offset = 0
        batch_size = 500
        while True:
            scopes = db.execute(
                select(WalletRenewalPlan.organization_id, WalletRenewalPlan.user_id)
                .where(
                    WalletRenewalPlan.enabled.is_(True),
                    WalletRenewalPlan.next_due_at <= horizon,
                )
                .order_by(WalletRenewalPlan.next_due_at, WalletRenewalPlan.id)
                .limit(batch_size)
                .offset(offset)
            ).all()
            if not scopes:
                break
            for organization_id, user_id in scopes:
                renewal_scopes += 1
                try:
                    result = wallet_finance_service.check_renewal_notice(
                        db, organization_id=organization_id, user_id=user_id,
                    )
                    if result.get("notice_due") and result.get("request"):
                        renewal_requests_ready += 1
                    db.commit()
                except Exception:  # noqa: BLE001
                    db.rollback()
                    renewal_errors += 1
            offset += len(scopes)

        retry_before = datetime.now(timezone.utc) - timedelta(hours=6)
        for _ in range(max(1, min(int(limit), 500))):
            row = db.scalar(
                select(WalletNotification)
                .where(
                    WalletNotification.email_sent_at.is_(None),
                    or_(
                        WalletNotification.email_last_attempt_at.is_(None),
                        WalletNotification.email_last_attempt_at <= retry_before,
                    ),
                )
                .order_by(WalletNotification.created_at, WalletNotification.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                db.rollback()
                break

            attempted += 1
            row.email_attempts = (row.email_attempts or 0) + 1
            row.email_last_attempt_at = datetime.now(timezone.utc)
            row.email_error = None
            user = db.get(User, row.user_id)
            if user is None or user.status != UserStatus.ACTIVE:
                row.email_error = "Account is not active."
                failed += 1
                db.commit()
                continue

            # Persist the retry window before the network call. A worker crash
            # during SMTP cannot cause another beat worker to immediately send
            # the same notification concurrently.
            recipient = user.email
            db.commit()
            subject = "AIOL wallet — " + row.title
            body = row.title + "\n\n" + row.body
            if row.finance_request_id:
                from app.models.wallet_finance import WalletFinanceRequest

                request = db.get(WalletFinanceRequest, row.finance_request_id)
                if request is not None:
                    body += "\n\nReference: " + request.public_reference
            body += "\n\nSign in to your AIOL account to review this wallet notice."
            try:
                email_delivery.send(to=recipient, subject=subject, body=body)
            except email_delivery.DeliveryNotConfigured as exc:
                row.email_error = str(exc)[:500]
                failed += 1
            except email_delivery.DeliveryFailed as exc:
                row.email_error = str(exc)[:500] or "Email delivery failed."
                failed += 1
            except Exception as exc:  # noqa: BLE001
                row.email_error = type(exc).__name__[:500]
                failed += 1
            else:
                row.email_sent_at = datetime.now(timezone.utc)
                row.email_error = None
                sent += 1
            db.commit()
        return {
            "renewal_scopes_checked": renewal_scopes,
            "renewal_requests_ready": renewal_requests_ready,
            "renewal_errors": renewal_errors,
            "email_attempted": attempted,
            "email_sent": sent,
            "email_failed": failed,
        }
    finally:
        db.close()


@celery_app.task(name="email.dispatch_outbox")
def dispatch_email_outbox(limit: int = 100) -> dict[str, int]:
    """Drain durable localized/support email messages using retryable SMTP delivery."""
    from app.services import email_campaign_service

    with SessionLocal() as db:
        return email_campaign_service.process_email_outbox(db, limit=limit)


@celery_app.task(name="email.process_lifecycle_campaigns")
def process_lifecycle_email_campaigns(limit: int = 250) -> dict[str, int]:
    """Schedule due onboarding/reactivation emails, then drain the durable outbox."""
    from app.services import email_campaign_service

    with SessionLocal() as db:
        scheduled = email_campaign_service.schedule_due_lifecycle_emails(db, limit=limit)
        delivered = email_campaign_service.process_email_outbox(db, limit=limit)
        return {"scheduled_" + key: value for key, value in scheduled.items()} | delivered


@celery_app.task(
    name="support.vacation_dialogue",
    bind=True,
    max_retries=2,
    default_retry_delay=15,
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_support_vacation_dialogue(
    self,
    ticket_id: str,
    user_message_id: str,
    assistant_message_id: str,
    generation: int,
    policy_id: str,
) -> dict:  # noqa: ANN001
    """Generate an away-mode reply outside the web request and always hand off on failure."""
    from app.services import support_dialogue

    task_id = str(self.request.id)
    kwargs = {
        "ticket_id": ticket_id,
        "user_message_id": user_message_id,
        "assistant_message_id": assistant_message_id,
        "generation": generation,
        "policy_id": policy_id,
    }
    try:
        with SessionLocal() as db:
            result = support_dialogue.process_queued_reply(db, **kwargs, task_id=task_id)
    except Exception as exc:  # noqa: BLE001
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        logging.getLogger(__name__).exception(
            "Vacation support dialogue exhausted retries for ticket %s", ticket_id
        )
        with SessionLocal() as db:
            result = support_dialogue.finish_queued_reply(db, **kwargs, answer=None)

    if result.get("status") != "in_progress":
        try:
            dispatch_email_outbox.delay()
        except Exception:  # noqa: BLE001
            # The durable email outbox is picked up by its periodic sweep.
            pass
    return result


@celery_app.task(name="support.dispatch_channel_outbox")
def dispatch_support_channel_outbox(limit: int = 100) -> dict[str, int]:
    """Drain durable Telegram/WhatsApp support replies with bounded retries."""
    from app.services import support_channel_service

    with SessionLocal() as db:
        return support_channel_service.process_outbox(db, limit=limit)


@celery_app.task(name="support.purge_expired_channel_link_tokens")
def purge_expired_support_channel_link_tokens() -> int:
    """Remove expired one-time pairing-token hashes on a bounded schedule."""
    from app.services import support_channel_service

    with SessionLocal() as db:
        return support_channel_service.purge_expired_link_tokens(db)



@celery_app.task(name="support.purge_expired_ticket_attachments")
def purge_expired_support_ticket_attachments(limit: int = 500) -> int:
    """Remove expired, unclaimed attachment metadata and private files with retry on storage errors."""
    from sqlalchemy import delete, func, select
    from app.models.support_ticket import SupportTicket, SupportTicketAttachment
    from app.services.support_attachment_storage import get_support_attachment_store

    with SessionLocal() as db:
        due = db.execute(
            select(
                SupportTicketAttachment.id,
                SupportTicketAttachment.organization_id,
                SupportTicket.user_id,
            )
            .join(
                SupportTicket,
                (SupportTicket.id == SupportTicketAttachment.ticket_id)
                & (SupportTicket.organization_id == SupportTicketAttachment.organization_id),
            )
            .where(
                SupportTicketAttachment.message_id.is_(None),
                SupportTicketAttachment.expires_at <= func.now(),
            )
            .order_by(SupportTicketAttachment.expires_at, SupportTicketAttachment.id)
            .limit(max(1, min(int(limit), 1000)))
            .with_for_update(skip_locked=True, of=SupportTicketAttachment)
        ).all()
        store = get_support_attachment_store()
        removable_ids = []
        for attachment_id, organization_id, owner_user_id in due:
            try:
                store.delete(
                    organization_id=organization_id,
                    owner_user_id=owner_user_id,
                    attachment_id=attachment_id,
                )
            except OSError:
                # Leave the metadata row so the next scheduled run retries cleanup.
                continue
            removable_ids.append(attachment_id)
        if not removable_ids:
            return 0
        result = db.execute(delete(SupportTicketAttachment).where(
            SupportTicketAttachment.id.in_(removable_ids),
        ))
        db.commit()
        return int(result.rowcount or 0)


@celery_app.task(name="support.recover_attachment_publications")
def recover_support_attachment_publications() -> dict[str, int]:
    """Resolve staged support-attachment publications after crashes or ambiguous commits."""
    from app.ingestion.storage import get_store
    from app.services.support_attachment_storage import get_support_attachment_store
    from app.services.transactional_source_storage import (
        recover_original_source_publications,
    )

    with SessionLocal() as db:
        attachment_counts = get_support_attachment_store().recover(db)
        source_counts = recover_original_source_publications(get_store(), db)
        return {
            key: attachment_counts[key] + source_counts[key]
            for key in ("published", "adopted", "removed", "conflicts")
        }


@celery_app.task(name="knowledge_web_search.requeue_stalled")
def requeue_stalled_knowledge_web_searches() -> dict:
    from datetime import datetime, timezone
    from sqlalchemy import func, or_, select
    from app.models.knowledge_web_search import KnowledgeWebSearchRun as Run
    from app.services.knowledge_web_search_service import SEARCH_LEASE

    cutoff = datetime.now(timezone.utc) - SEARCH_LEASE
    with SessionLocal() as db:
        ids = db.scalars(select(Run.id).where(or_(
            (Run.status == "queued") & (Run.created_at < cutoff),
            (Run.status == "running") & (func.coalesce(Run.lease_at, Run.started_at, Run.created_at) < cutoff),
        )).order_by(Run.created_at, Run.id).limit(100)).all()
    for run_id in ids:
        execute_knowledge_web_search.delay(str(run_id))
    return {"queued": len(ids)}


@celery_app.task(name="knowledge_web_search.execute_run")
def execute_knowledge_web_search(run_id: str) -> dict:
    """Run one durable, tenant-scoped online source discovery session."""
    from app.services.knowledge_web_search_service import execute_run
    from app.models.knowledge_web_search import KnowledgeWebSearchRun

    with SessionLocal() as db:
        run = db.get(KnowledgeWebSearchRun, UUID(run_id))
        if run is not None:
            schedule_id = (run.refresh_options or {}).get("schedule_id")
            if schedule_id:
                from app.models.knowledge_web_search import KnowledgeRefreshSchedule
                from datetime import datetime, timezone
                schedule = db.get(KnowledgeRefreshSchedule, UUID(schedule_id))
                if schedule is None or schedule.status != "active":
                    run.status = "failed"
                    run.error_kind = "schedule_paused"
                    run.error_message = "The owner paused or cancelled this scheduled discovery."
                    db.commit()
                    return {"status": "failed", "reason": "schedule_paused"}
                expiry = schedule.authorization_expires_at
                if schedule.auto_process_authorized and (expiry is None or expiry <= datetime.now(timezone.utc)):
                    schedule.status, schedule.next_run_at = "paused", None
                    schedule.last_error = "Automatic processing authorization expired; review and save the schedule to resume."
                    run.status = "failed"
                    run.error_kind = "schedule_authorization_expired"
                    run.error_message = schedule.last_error
                    db.commit()
                    return {"status": "failed", "reason": "schedule_authorization_expired"}
        result = execute_run(db, run_id=UUID(run_id))
        if result.get("status") == "skipped":
            return result
        run = db.get(KnowledgeWebSearchRun, UUID(run_id))
        if run is not None and (run.refresh_options or {}).get("auto_process_authorized") \
                and run.status in ("completed", "partial"):
            from app.services import knowledge_web_search_service as search
            from app.models.knowledge_web_search import KnowledgeRefreshSchedule
            from datetime import datetime, timezone
            schedule = db.get(KnowledgeRefreshSchedule, UUID(run.refresh_options["schedule_id"]))
            expiry = schedule.authorization_expires_at if schedule else None
            if schedule is not None and schedule.status == "active" and expiry is not None \
                    and expiry > datetime.now(timezone.utc):
                count = min(schedule.max_sources_per_run, run.result_count)
                if count:
                    search.set_selection(db, run=run, result_ids=[], selected=None,
                                         select_all=None, select_top_n=count)
                    enqueue_scheduled_source_batch.delay(str(run.id))
        return result


@celery_app.task(name="knowledge_web_search.enqueue_scheduled_source_batch")
def enqueue_scheduled_source_batch(run_id: str) -> dict:
    """Queue at most one bounded batch; requeue the task for arbitrary result counts."""
    from app.models.knowledge_web_search import KnowledgeRefreshSchedule, KnowledgeWebSearchRun
    from app.services import knowledge_web_search_service as search

    with SessionLocal() as db:
        run = db.get(KnowledgeWebSearchRun, UUID(run_id))
        if run is None or not (run.refresh_options or {}).get("schedule_id"):
            return {"status": "skipped", "reason": "not a scheduled run"}
        try:
            schedule_id = UUID(run.refresh_options["schedule_id"])
        except (KeyError, TypeError, ValueError):
            return {"status": "skipped", "reason": "invalid schedule reference"}
        schedule = db.get(KnowledgeRefreshSchedule, schedule_id)
        if schedule is None or schedule.status != "active" or not schedule.auto_process_authorized:
            return {"status": "paused", "queued_count": 0}
        from datetime import datetime, timezone
        if schedule.authorization_expires_at is None or schedule.authorization_expires_at <= datetime.now(timezone.utc):
            schedule.status, schedule.next_run_at = "paused", None
            schedule.last_error = "Automatic processing authorization expired; review and save the schedule to resume."
            db.commit()
            return {"status": "authorization_expired", "queued_count": 0}
        outcome = search.import_selected(db, run=run, actor_user_id=run.owner_user_id)
        failures = []
        for item in outcome.get("items", []):
            try:
                ingest_document_job.delay(item["job_id"])
            except Exception as exc:  # noqa: BLE001
                failures.append(item["result_id"])
                search.mark_import_dispatch_failed(db, run=run, result_id=UUID(item["result_id"]))
                logging.getLogger(__name__).warning(
                    "scheduled source dispatch failed for run %s: %s", run.id, type(exc).__name__,
                )
        if outcome.get("remaining_count", 0) and not failures:
            enqueue_scheduled_source_batch.apply_async(args=[run_id], countdown=1)
        return {"status": "queued", "queued_count": outcome.get("queued_count", 0),
                "remaining_count": outcome.get("remaining_count", 0), "dispatch_errors": len(failures)}


@celery_app.task(name="knowledge_web_search.process_due_schedules")
def process_due_knowledge_refresh_schedules(limit: int = 50) -> dict:
    """Claim due owner-scoped schedules and enqueue discovery/recheck runs."""
    from app.models.knowledge_web_search import KnowledgeWebSearchRun
    from app.services import knowledge_refresh_schedule_service

    with SessionLocal() as db:
        result = knowledge_refresh_schedule_service.process_due_schedules(db, limit=limit)
        run_ids = [*result["search_run_ids"], *result["refresh_run_ids"]]
        runs = db.query(KnowledgeWebSearchRun).filter(KnowledgeWebSearchRun.id.in_(
            [UUID(value) for value in run_ids],
        )).all() if run_ids else []
        auto_ids = [str(run.id) for run in runs if (run.refresh_options or {}).get("auto_process_authorized")]
    for run_id in result["search_run_ids"]:
        execute_knowledge_web_search.delay(run_id)
    for run_id in result["refresh_run_ids"]:
        if run_id in auto_ids:
            enqueue_scheduled_source_batch.delay(run_id)
    return result
