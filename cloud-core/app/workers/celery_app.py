"""
Celery application instance — the "worker execution foundation" master
spec section 17 asks Phase 5 to build on top of. `app/workers/` was
empty scaffolding through Phase 4 (see docs/development.md's Phase 3
STATUS note); this is the first real task wired up.

Broker/backend both point at `settings.REDIS_URL` (already configured
since Phase 0, previously unused). Results are ignored on purpose:
`ResearchTask.status`/`.result` in Postgres are the durable source of
truth for a task's outcome (the same "make the database, not the task
queue, the record of what happened" principle already implicit in every
other service in this codebase) — Celery's own result backend would
just be a second, redundant, more-ephemeral copy of the same
information.
"""

from celery import Celery

from app.core.config import settings

celery_app = Celery("ai_operating_layer", broker=settings.REDIS_URL)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_ignore_result=True,
    # Periodic jobs. They require a `celery beat` process
    # alongside the worker (see docs/phase17/PHASE17_EXCEPTION_REGISTER.md).
    beat_schedule={
        "audit-logs-purge-archive": {
            "task": "audit_logs.purge_archive",
            "schedule": 3600.0,
        },
        "ai-executions-reclaim-stale": {
            "task": "ai_executions.reclaim_stale",
            "schedule": float(settings.AI_EXECUTION_RECLAIM_INTERVAL_SECONDS),
        },
        # ADR-131: dead workers and reset provider limits.
        "synthesis-recover-queued": {
            "task": "synthesis.recover_queued",
            "schedule": 300.0,
        },
        "chat-recover-research": {
            "task": "chat.recover_research_requests",
            "schedule": 300.0,
        },
        "ai-center-recover-jobs": {
            "task": "ai_center.recover_jobs",
            "schedule": float(settings.AI_JOB_RECOVERY_INTERVAL_SECONDS),
        },
        # ADR-138: Device Intelligence retention — observations past DEVICE_OBSERVATION_RETENTION_DAYS and
        # challenges that can no longer be used are deleted.
        # V5-processing-stale-sweeper: ingestion jobs whose worker died stop looking busy.
        "documents-reclaim-stalled": {
            "task": "documents.reclaim_stalled",
            "schedule": float(settings.INGESTION_RECLAIM_INTERVAL_SECONDS),
        },
        "knowledge-web-search-requeue-stalled": {
            "task": "knowledge_web_search.requeue_stalled",
            "schedule": 300.0,
        },
        "knowledge-refresh-schedules": {
            "task": "knowledge_web_search.process_due_schedules",
            "schedule": 300.0,
        },
        "devices-purge-expired": {
            "task": "devices.purge_expired",
            "schedule": float(settings.DEVICE_PURGE_INTERVAL_SECONDS),
        },
        "chat-purge-expired-conversations": {
            "task": "chat.purge_expired_conversations",
            "schedule": 3600.0,
        },
        # Wallet notices are durable in Postgres; Celery beat retries email delivery
        # while in-app notifications remain available.
        "wallet-notification-email-delivery": {
            "task": "billing.process_wallet_renewals_and_notifications",
            "schedule": 3600.0,
        },
        # Onboarding reminders, opted-in reactivation offers, support mail, and retries.
        "email-lifecycle-campaigns": {
            "task": "email.process_lifecycle_campaigns",
            "schedule": 900.0,
        },
        "support-channel-outbox": {
            "task": "support.dispatch_channel_outbox",
            "schedule": 30.0,
        },
        "support-channel-link-token-retention": {
            "task": "support.purge_expired_channel_link_tokens",
            "schedule": 3600.0,
        },
        "support-ticket-attachment-retention": {
            "task": "support.purge_expired_ticket_attachments",
            "schedule": 900.0,
        },
        "support-attachment-publication-recovery": {
            "task": "support.recover_attachment_publications",
            "schedule": 300.0,
        },
    },
)

# Explicit import rather than celery_app.autodiscover_tasks(): this
# project has exactly one task module today, and an explicit import is
# easier to follow than relying on Celery's package-scanning behavior
# for a single file. Add further `import app.workers.<module>` lines
# here as more task modules are introduced.
import app.workers.tasks  # noqa: E402,F401
