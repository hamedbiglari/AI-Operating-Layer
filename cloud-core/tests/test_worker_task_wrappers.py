"""Task wrappers own their sessions, convert identifiers, and preserve service outcomes."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from celery.exceptions import Retry

from app.models.enums import SyncJobStatus
from app.workers import tasks


class _Session:
    def __init__(self):
        self.rows = {}
        self.closed = False
        self.entered = 0
        self.exited = 0
        self.commits = 0

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *_):
        self.exited += 1

    def close(self):
        self.closed = True

    def refresh(self, *_args, **_kwargs):
        return None

    def get(self, model, key):
        return self.rows.get((model, key))

    def commit(self):
        self.commits += 1


def _session_factory(monkeypatch, db):
    import app.db.session as session_module

    monkeypatch.setattr(tasks, "SessionLocal", lambda: db)
    monkeypatch.setattr(session_module, "SessionLocal", lambda: db)


def test_research_and_ingestion_tasks_convert_ids_sync_status_and_retry(monkeypatch):
    import app.services.ingestion_job_service as ingestion
    import app.services.knowledge_web_search_service as search
    import app.services.research_task_service as research

    db = _Session()
    _session_factory(monkeypatch, db)
    calls = []
    monkeypatch.setattr(research, "execute_research_task", lambda session, **kwargs: calls.append((session, kwargs)))
    task_id, org_id = uuid.uuid4(), uuid.uuid4()
    tasks.execute_research_task_job.run(str(task_id), str(org_id))
    assert calls == [(db, {"task_id": task_id, "organization_id": org_id, "actor_user_id": None})]
    assert db.closed is True

    db.closed = False
    job_id = uuid.uuid4()
    from app.models.sync_job import SyncJob

    db.rows[(SyncJob, job_id)] = SimpleNamespace(status=SyncJobStatus.RETRYING, error_message="provider retry")
    ingestion_calls, sync_calls = [], []
    monkeypatch.setattr(ingestion, "run_ingestion_job", lambda session, **kwargs:
                        ingestion_calls.append((session, kwargs)) or {"status": "retrying"})
    monkeypatch.setattr(search, "sync_import_status", lambda session, **kwargs: sync_calls.append((session, kwargs)) or 1)
    retry_calls = []
    def retry_task(*, exc):
        retry_calls.append(exc)
        raise Retry()
    monkeypatch.setattr(tasks.ingest_document_job, "retry", retry_task)
    with pytest.raises(Retry):
        tasks.ingest_document_job.run(str(job_id))
    assert ingestion_calls == [(db, {"job_id": job_id})]
    assert sync_calls == [(db, {"job_id": job_id})]
    assert len(retry_calls) == 1 and str(retry_calls[0]) == "provider retry"
    assert db.entered == 1 and db.exited == 1

    db.rows[(SyncJob, job_id)] = SimpleNamespace(status=SyncJobStatus.SUCCEEDED, error_message=None)
    result = tasks.ingest_document_job.run(str(job_id))
    assert result == {"status": "retrying"}


def test_worker_reclaim_policy_and_visibility_wrappers_return_real_service_results(monkeypatch):
    import app.services.ai_execution_service as executions
    import app.services.background_policy_service as policy
    import app.services.ingestion_job_service as ingestion
    import app.services.visibility_run_service as visibility

    db = _Session()
    _session_factory(monkeypatch, db)
    job_ids = [SimpleNamespace(id=uuid.uuid4()), SimpleNamespace(id=uuid.uuid4())]
    monkeypatch.setattr(ingestion, "reclaim_stalled", lambda session: job_ids)
    assert tasks.reclaim_stalled_ingestions.run() == {"reclaimed": [str(value.id) for value in job_ids]}

    monkeypatch.setattr(executions, "reclaim_stale_executions", lambda session, **kwargs:
                        kwargs["older_than_seconds"] or 0)
    assert tasks.reclaim_stale_ai_executions.run(90) == {"reclaimed": 90}
    assert tasks.reclaim_stale_ai_executions.run(0)["reclaimed"] > 0

    account_ids = [uuid.uuid4()]
    decision = SimpleNamespace(allowed=True, reason="policy allows", allowed_account_ids=account_ids,
                               routing_mode="manual_single", max_cost_per_run=2.5)
    monkeypatch.setattr(policy, "check_background_policy", lambda *a, **k: decision)
    org_id = uuid.uuid4()
    assert tasks.check_task_eligibility.run(str(org_id), "research") == {
        "allowed": True, "reason": "policy allows", "allowed_account_ids": [str(account_ids[0])],
        "routing_mode": "manual_single", "max_cost_per_run": 2.5,
    }

    run_id, actor_id = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(visibility, "execute_run", lambda session, **kwargs: kwargs)
    assert tasks.execute_visibility_run.run(str(run_id), str(actor_id)) == {
        "run_id": run_id, "actor_user_id": actor_id,
    }


def test_ai_job_recovery_requeues_only_service_selected_ids(monkeypatch):
    import app.models.ai_center as ai_models
    import app.services.ai_job_service as jobs

    db = _Session()
    _session_factory(monkeypatch, db)
    job_id = uuid.uuid4()
    missing_id = uuid.uuid4()
    db.rows[(ai_models.AIJob, job_id)] = SimpleNamespace(status="queued", id=job_id)
    db.rows[(ai_models.AIJob, missing_id)] = None
    calls = []
    monkeypatch.setattr(jobs, "run_job", lambda session, job: {"job_id": str(job.id)})
    assert tasks.run_ai_job.run(str(missing_id)) == {"skipped": True}
    assert tasks.run_ai_job.run(str(job_id)) == {"job_id": str(job_id)}

    requeued = [uuid.uuid4(), uuid.uuid4()]
    monkeypatch.setattr(jobs, "recover_jobs", lambda session: {"requeued": requeued, "examined": 4})
    monkeypatch.setattr(tasks.run_ai_job, "delay", lambda value: calls.append(value))
    result = tasks.recover_ai_jobs.run()
    assert calls == [str(value) for value in requeued]
    assert result == {"requeued": [str(value) for value in requeued], "examined": 4}


def test_ai_job_worker_finalizes_component_review_on_success_and_failure(monkeypatch):
    from app.models.ai_center import AIJob
    import app.services.ai_job_service as jobs
    import app.services.knowledge_component_audit_service as audits

    db = _Session()
    _session_factory(monkeypatch, db)
    job_id = uuid.uuid4()
    job = SimpleNamespace(id=job_id, stage="component_audit_review", status="queued")
    db.rows[(AIJob, job_id)] = job
    finalized = []
    monkeypatch.setattr(audits, "apply_semantic_review_result",
                        lambda session, *, job: finalized.append((session, job.id)))
    monkeypatch.setattr(jobs, "run_job", lambda session, row:
                        setattr(row, "status", "completed") or {"status": "completed"})

    assert tasks.run_ai_job.run(str(job_id)) == {"status": "completed"}
    assert finalized == [(db, job_id)]
    assert db.closed is True

    db.closed = False
    job.status = "queued"

    def crash_after_blocking(_session, row):
        row.status = "blocked"
        raise RuntimeError("provider pipeline failed")

    monkeypatch.setattr(jobs, "run_job", crash_after_blocking)
    with pytest.raises(RuntimeError, match="provider pipeline failed"):
        tasks.run_ai_job.run(str(job_id))
    assert finalized == [(db, job_id), (db, job_id)]
    assert db.closed is True


def test_synthesis_workspace_and_chat_task_wrappers_handle_missing_and_success(monkeypatch):
    import app.models.synthesis as synthesis_models
    import app.services.chat_research_service as chat
    import app.services.synthesis_service as synthesis
    import app.services.workspace_service as workspace

    db = _Session()
    _session_factory(monkeypatch, db)
    run_id, command_id, request_id, org_id = (uuid.uuid4() for _ in range(4))
    db.rows[(synthesis_models.SynthesisRun, run_id)] = SimpleNamespace(id=run_id, status="completed")
    monkeypatch.setattr(synthesis, "advance", lambda session, run: run)
    assert tasks.advance_synthesis_run.run(str(uuid.uuid4())) == {"skipped": True}
    assert tasks.advance_synthesis_run.run(str(run_id)) == {"status": "completed"}

    monkeypatch.setattr(workspace, "execute", lambda session, **kwargs: kwargs)
    assert tasks.execute_workspace_command.run(str(command_id), 7) == {"command_id": command_id, "version": 7}

    monkeypatch.setattr(chat, "run_by_id", lambda session, **kwargs: None)
    assert tasks.run_chat_research_request.run(str(request_id), str(org_id)) == {"skipped": True}
    monkeypatch.setattr(chat, "run_by_id", lambda session, **kwargs: SimpleNamespace(state="completed", sources_added=3))
    assert tasks.run_chat_research_request.run(str(request_id), str(org_id)) == {
        "state": "completed", "sources_added": 3,
    }


def test_wallet_renewal_worker_checks_each_scope_and_records_email_outcomes(
    db_session, register_org, monkeypatch,
):
    from datetime import datetime, timedelta, timezone

    import app.models.wallet_finance as finance_models
    import app.models.user as user_models
    import app.services.email_delivery as delivery
    import app.services.wallet_finance_service as finance

    accounts = [register_org() for _ in range(3)]
    identities = [
        (uuid.UUID(value["organization"]["id"]), uuid.UUID(value["user"]["id"]))
        for value in accounts
    ]
    users = [db_session.get(user_models.User, user_id) for _, user_id in identities]
    users[1].status = user_models.UserStatus.DEACTIVATED

    now = datetime.now(timezone.utc)
    for organization_id, user_id in identities:
        db_session.add(finance_models.WalletRenewalPlan(
            organization_id=organization_id,
            user_id=user_id,
            amount_cents=2500,
            currency="USD",
            renewal_day=now.day,
            notice_days=5,
            enabled=True,
            next_due_at=now + timedelta(days=4),
        ))

    notices = {}
    for title, account_index in (
        ("sent", 0), ("not-configured", 0), ("delivery-failed", 0),
        ("unexpected", 0), ("inactive", 1), ("recent", 2),
    ):
        organization_id, user_id = identities[account_index]
        row = finance_models.WalletNotification(
            organization_id=organization_id,
            user_id=user_id,
            notification_type="renewal_due",
            title=title,
            body="A wallet action is ready.",
            idempotency_key=f"worker-test:{title}",
        )
        if title == "recent":
            row.email_attempts = 3
            row.email_last_attempt_at = now
        db_session.add(row)
        notices[title] = row
    db_session.flush()
    assert db_session.query(finance_models.WalletNotification).count() == 6
    assert db_session.query(finance_models.WalletRenewalPlan).count() == 3
    db_session.commit()

    outcomes = {
        identities[0]: {"notice_due": True, "request": {"id": "request-1"}},
        identities[1]: RuntimeError("wallet state unavailable"),
        identities[2]: {"notice_due": False, "request": None},
    }

    def check_notice(_db, *, organization_id, user_id):
        outcome = outcomes[(organization_id, user_id)]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(finance, "check_renewal_notice", check_notice)
    sent_subjects = []

    def send(*, to, subject, body):
        assert to.endswith("@example.dev")
        assert "Sign in to your AIOL account" in body
        sent_subjects.append(subject)
        title = subject.removeprefix("AIOL wallet — ")
        if title == "not-configured":
            raise delivery.DeliveryNotConfigured("SMTP is not configured")
        if title == "delivery-failed":
            raise delivery.DeliveryFailed("")
        if title == "unexpected":
            raise RuntimeError("transport implementation detail")

    monkeypatch.setattr(delivery, "send", send)
    monkeypatch.setattr(tasks, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(db_session, "close", lambda: None)

    result = tasks.process_wallet_renewals_and_notifications.run(limit=10)

    assert result == {
        "renewal_scopes_checked": 3,
        "renewal_requests_ready": 1,
        "renewal_errors": 1,
        "email_attempted": 5,
        "email_sent": 1,
        "email_failed": 4,
    }
    assert len(sent_subjects) == 4
    assert notices["sent"].email_sent_at is not None
    assert notices["sent"].email_attempts == 1 and notices["sent"].email_error is None
    assert notices["not-configured"].email_error == "SMTP is not configured"
    assert notices["delivery-failed"].email_error == "Email delivery failed."
    assert notices["unexpected"].email_error == "RuntimeError"
    assert notices["inactive"].email_error == "Account is not active."
    assert notices["recent"].email_attempts == 3


def test_scheduled_search_worker_blocks_paused_or_expired_authorization_and_caps_auto_selection(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.models.knowledge_web_search import KnowledgeRefreshSchedule, KnowledgeWebSearchRun
    import app.services.knowledge_web_search_service as search

    db = _Session()
    _session_factory(monkeypatch, db)
    now = datetime.now(timezone.utc)
    paused_id, expired_id, valid_id = (uuid.uuid4() for _ in range(3))
    paused = SimpleNamespace(id=paused_id, refresh_options={"schedule_id": str(uuid.uuid4())})
    db.rows[(KnowledgeWebSearchRun, paused_id)] = paused
    assert tasks.execute_knowledge_web_search.run(str(paused_id)) == {
        "status": "failed", "reason": "schedule_paused",
    }
    assert paused.status == "failed" and paused.error_kind == "schedule_paused"

    expired_schedule_id = uuid.uuid4()
    expired = SimpleNamespace(
        id=expired_id, status="queued", error_kind=None, error_message=None,
        refresh_options={"schedule_id": str(expired_schedule_id)},
    )
    expired_schedule = SimpleNamespace(
        id=expired_schedule_id, status="active", auto_process_authorized=True,
        authorization_expires_at=now - timedelta(seconds=1), next_run_at=now,
        last_error=None,
    )
    db.rows[(KnowledgeWebSearchRun, expired_id)] = expired
    db.rows[(KnowledgeRefreshSchedule, expired_schedule_id)] = expired_schedule
    assert tasks.execute_knowledge_web_search.run(str(expired_id)) == {
        "status": "failed", "reason": "schedule_authorization_expired",
    }
    assert expired.status == "failed" and expired_schedule.status == "paused"
    assert expired_schedule.next_run_at is None and db.commits == 2

    schedule_id = uuid.uuid4()
    valid = SimpleNamespace(
        id=valid_id, status="queued", result_count=12,
        refresh_options={"schedule_id": str(schedule_id), "auto_process_authorized": True},
    )
    schedule = SimpleNamespace(
        id=schedule_id, status="active", auto_process_authorized=True,
        authorization_expires_at=now + timedelta(days=1), max_sources_per_run=3,
    )
    db.rows[(KnowledgeWebSearchRun, valid_id)] = valid
    db.rows[(KnowledgeRefreshSchedule, schedule_id)] = schedule
    monkeypatch.setattr(search, "execute_run", lambda _db, *, run_id:
                        setattr(valid, "status", "completed") or {"run_id": str(run_id)})
    selections, batches = [], []
    monkeypatch.setattr(search, "set_selection", lambda _db, **kwargs:
                        selections.append(kwargs) or {"selected_count": kwargs["select_top_n"]})
    monkeypatch.setattr(tasks.enqueue_scheduled_source_batch, "delay", lambda run_id: batches.append(run_id))
    assert tasks.execute_knowledge_web_search.run(str(valid_id)) == {"run_id": str(valid_id)}
    assert selections[0]["select_top_n"] == 3 and selections[0]["select_all"] is None
    assert batches == [str(valid_id)]


def test_scheduled_import_worker_bounds_batches_and_records_dispatch_failures(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from app.models.knowledge_web_search import KnowledgeRefreshSchedule, KnowledgeWebSearchRun
    import app.services.knowledge_web_search_service as search

    db = _Session()
    _session_factory(monkeypatch, db)
    run_id = uuid.uuid4()
    run = SimpleNamespace(id=run_id, owner_user_id=uuid.uuid4(), refresh_options={})
    db.rows[(KnowledgeWebSearchRun, run_id)] = run
    assert tasks.enqueue_scheduled_source_batch.run(str(run_id)) == {
        "status": "skipped", "reason": "not a scheduled run",
    }

    run.refresh_options = {"schedule_id": "invalid"}
    assert tasks.enqueue_scheduled_source_batch.run(str(run_id)) == {
        "status": "skipped", "reason": "invalid schedule reference",
    }
    schedule_id = uuid.uuid4()
    run.refresh_options = {"schedule_id": str(schedule_id)}
    schedule = SimpleNamespace(
        id=schedule_id, status="active", auto_process_authorized=True,
        authorization_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        next_run_at=datetime.now(timezone.utc), last_error=None,
    )
    db.rows[(KnowledgeRefreshSchedule, schedule_id)] = schedule
    assert tasks.enqueue_scheduled_source_batch.run(str(run_id)) == {
        "status": "authorization_expired", "queued_count": 0,
    }
    assert schedule.status == "paused" and db.commits == 1
    assert tasks.enqueue_scheduled_source_batch.run(str(run_id)) == {"status": "paused", "queued_count": 0}
    assert db.commits == 1

    schedule.status = "active"
    schedule.authorization_expires_at = datetime.now(timezone.utc) + timedelta(days=1)
    results = [uuid.uuid4(), uuid.uuid4()]
    outcome = {"items": [
        {"job_id": "job-1", "result_id": str(results[0])},
        {"job_id": "job-2", "result_id": str(results[1])},
    ], "queued_count": 2, "remaining_count": 5}
    imports, dispatch_errors, delayed = [], [], []
    monkeypatch.setattr(search, "import_selected", lambda _db, **kwargs:
                        imports.append(kwargs["actor_user_id"]) or outcome)
    def fail_second(job_id):
        if job_id == "job-2":
            raise RuntimeError("broker unavailable")
    monkeypatch.setattr(tasks.ingest_document_job, "delay", fail_second)
    monkeypatch.setattr(search, "mark_import_dispatch_failed", lambda _db, **kwargs:
                        dispatch_errors.append(kwargs["result_id"]))
    monkeypatch.setattr(tasks.enqueue_scheduled_source_batch, "apply_async", lambda **kwargs:
                        delayed.append(kwargs))
    result = tasks.enqueue_scheduled_source_batch.run(str(run_id))
    assert result == {"status": "queued", "queued_count": 2, "remaining_count": 5, "dispatch_errors": 1}
    assert imports == [run.owner_user_id] and dispatch_errors == [results[1]]
    assert delayed == []

    monkeypatch.setattr(tasks.ingest_document_job, "delay", lambda _job_id: None)
    retry = tasks.enqueue_scheduled_source_batch.run(str(run_id))
    assert retry["dispatch_errors"] == 0 and retry["remaining_count"] == 5
    assert delayed == [{"args": [str(run_id)], "countdown": 1}]


def test_due_schedule_worker_dispatches_search_and_only_authorized_refresh_batches(monkeypatch):
    from app.models.knowledge_web_search import KnowledgeWebSearchRun
    import app.services.knowledge_refresh_schedule_service as schedules

    class Query:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *_args, **_kwargs):
            return self

        def all(self):
            return self.rows

    db = _Session()
    runs = [
        SimpleNamespace(id=uuid.uuid4(), refresh_options={}),
        SimpleNamespace(id=uuid.uuid4(), refresh_options={"auto_process_authorized": True}),
    ]
    db.query = lambda model: Query(runs if model is KnowledgeWebSearchRun else [])
    _session_factory(monkeypatch, db)
    result = {
        "search_run_ids": [str(runs[0].id)],
        "refresh_run_ids": [str(runs[1].id), str(uuid.uuid4())],
        "processed": 3,
    }
    monkeypatch.setattr(schedules, "process_due_schedules", lambda _db, *, limit: {
        **result, "limit": limit,
    })
    searches, batches = [], []
    monkeypatch.setattr(tasks.execute_knowledge_web_search, "delay", lambda run_id: searches.append(run_id))
    monkeypatch.setattr(tasks.enqueue_scheduled_source_batch, "delay", lambda run_id: batches.append(run_id))

    assert tasks.process_due_knowledge_refresh_schedules.run(7) == {**result, "limit": 7}
    assert searches == [str(runs[0].id)]
    assert batches == [str(runs[1].id)]
