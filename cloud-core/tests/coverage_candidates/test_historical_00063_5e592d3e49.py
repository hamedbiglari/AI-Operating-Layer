"""Database regressions for ingestion worker scoping, authorization, and failures."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.ingestion import url_source
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.knowledge_web_search import KnowledgeRefreshSchedule
from app.models.sync_job import SyncJob
from app.security import rate_limit
from app.services import ingestion_job_service, ingestion_service


URL = "https://example.invalid/ingestion-regression"
SCOPE_REFUSAL = {"status": "skipped", "reason": "job not found for this organization"}


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Shadow the Redis-backed conftest fixture for this module."""
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: None)


@pytest.fixture
def url_job(db_session, register_org):
    account = register_org()
    owner_id = UUID(account["user"]["id"])
    job = SyncJob(
        organization_id=UUID(account["organization"]["id"]),
        owner_user_id=owner_id,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.QUEUED,
        payload={"kind": "url", "url": URL, "source_id": str(uuid4()), "owner_user_id": str(owner_id)},
    )
    db_session.add(job)
    db_session.commit()
    return job, account


@pytest.fixture
def fetch_calls(monkeypatch):
    calls = []

    def unexpected_fetch(url, **kwargs):
        calls.append(url)
        raise AssertionError("This job must stop before fetching its URL")

    monkeypatch.setattr(url_source, "fetch_url", unexpected_fetch)
    return calls


def test_create_requires_owner_without_inserting_job(db_session):
    count_jobs = select(func.count()).select_from(SyncJob)
    before = db_session.scalar(count_jobs)
    with pytest.raises(ValueError, match="An owner user is required for document ingestion"):
        ingestion_job_service.create_ingestion_job(
            db_session,
            organization_id=uuid4(),
            site_id=None,
            source_id=uuid4(),
            document_id=uuid4(),
            conversion_id=uuid4(),
            source_hash="a" * 64,
            actor_user_id=None,
            owner_user_id=None,
        )
    assert db_session.scalar(count_jobs) == before


def test_job_from_another_organization_is_skipped(db_session, register_org, url_job, fetch_calls):
    job, _ = url_job
    other_org = UUID(register_org()["organization"]["id"])

    result = ingestion_job_service.run_ingestion_job(
        db_session, job_id=job.id, organization_id=other_org,
    )

    db_session.refresh(job)
    assert result == SCOPE_REFUSAL
    assert job.status == SyncJobStatus.QUEUED
    assert job.attempts == 0
    assert job.started_at is None
    assert fetch_calls == []


def test_job_is_skipped_if_owner_lookup_no_longer_finds_it(db_session, url_job, fetch_calls, monkeypatch):
    job, _ = url_job
    lookups = []

    def missing_at_owner_lookup(session, *, job_id, organization_id, user_id):
        assert session is db_session
        lookups.append((job_id, organization_id, user_id))
        return None

    monkeypatch.setattr(ingestion_job_service, "get_job", missing_at_owner_lookup)
    result = ingestion_job_service.run_ingestion_job(
        db_session, job_id=job.id, organization_id=job.organization_id,
    )

    db_session.refresh(job)
    assert lookups == [(job.id, job.organization_id, job.owner_user_id)]
    assert result == SCOPE_REFUSAL
    assert job.status == SyncJobStatus.QUEUED
    assert job.attempts == 0
    assert job.started_at is None
    assert fetch_calls == []


def test_invalid_schedule_identifier_is_a_permanent_authorization_failure(db_session, url_job, fetch_calls):
    job, _ = url_job
    job.payload = {**job.payload, "refresh_schedule_id": "invalid-schedule-id"}
    db_session.commit()

    result = ingestion_job_service.run_ingestion_job(db_session, job_id=job.id, organization_id=job.organization_id)

    db_session.refresh(job)
    reason = "Scheduled source processing authorization is no longer active."
    assert result == {"status": "error", "error": reason, "retryable": False}
    assert job.status == SyncJobStatus.FAILED
    assert job.attempts == 1
    assert job.completed_at is not None
    assert job.error_message == reason
    assert fetch_calls == []


@pytest.mark.parametrize("conversion_status", ["succeeded", "unsupported"])
def test_authorized_schedule_runs_job_and_persists_conversion_verdict(
    db_session, client, url_job, fetch_calls, monkeypatch, conversion_status,
):
    job, account = url_job
    response = client.post(
        "/api/v1/knowledge",
        headers=account["headers"],
        json={"canonical_name": "Scheduled ingestion regression", "object_type": "topic"},
    )
    assert response.status_code == 201, response.text
    schedule = KnowledgeRefreshSchedule(
        organization_id=job.organization_id,
        owner_user_id=job.owner_user_id,
        knowledge_object_id=UUID(response.json()["id"]),
        frequency="daily",
        run_mode="recheck_urls",
        status="active",
        auto_process_authorized=True,
        authorization_expires_at=datetime.now(timezone.utc) + timedelta(days=1),
    )
    db_session.add(schedule)
    db_session.flush()
    document_id, conversion_id = uuid4(), uuid4()
    job.payload = {
        "refresh_schedule_id": str(schedule.id),
        "document_id": str(document_id),
        "conversion_id": str(conversion_id),
        "enable_ocr": False,
    }
    db_session.commit()
    outcome = {"conversion_status": conversion_status, "document_id": str(document_id)}
    calls = []

    def process_conversion(session, **kwargs):
        assert session is db_session
        calls.append(kwargs)
        return outcome

    monkeypatch.setattr(ingestion_service, "process_pending_conversion", process_conversion)
    result = ingestion_job_service.run_ingestion_job(
        db_session, job_id=job.id, organization_id=job.organization_id,
    )

    db_session.refresh(job)
    assert result == {"status": "succeeded", **outcome}
    assert calls == [{
        "organization_id": job.organization_id,
        "document_id": document_id,
        "conversion_id": conversion_id,
        "enable_ocr": False,
        "ocr_languages": "eng",
        "providers": None,
        "sync_job_id": job.id,
    }]
    assert job.status == SyncJobStatus.SUCCEEDED
    assert job.attempts == 1
    assert job.completed_at is not None
    assert job.error_message is None
    assert job.payload["result"] == outcome
    assert fetch_calls == []


@pytest.mark.parametrize(
    ("with_baseline", "retryable", "state", "http_status", "expected_status"),
    [
        (False, False, "blocked", None, SyncJobStatus.FAILED),
        (True, False, "blocked", None, SyncJobStatus.FAILED),
        (True, True, "rate_limited", 429, SyncJobStatus.RETRYING),
    ],
)
def test_url_rejection_persists_failure_and_refresh_check_when_applicable(
    db_session, url_job, monkeypatch, with_baseline, retryable, state, http_status, expected_status,
):
    job, _ = url_job
    baseline = {"validation_count": 0}
    if with_baseline:
        job.payload = {**job.payload, "refresh_baseline": baseline}
        db_session.commit()
    monkeypatch.setenv("AIOL_REFRESH_FULL_FETCH_EVERY", "5")
    monkeypatch.setenv("AIOL_REFRESH_VALIDATOR_MAX_AGE_HOURS", "168")
    message = "Fetch rejected: " + "detail " * 80
    calls = []

    def reject_fetch(db, *, url, etag, last_modified, force_unconditional, **kwargs):
        calls.append((url, etag, last_modified, force_unconditional))
        raise url_source.UrlRejected(message, state=state, status_code=http_status, retryable=retryable)

    monkeypatch.setattr("app.services.url_ingestion_service.fetch_and_ingest_url", reject_fetch)
    result = ingestion_job_service.run_ingestion_job(db_session, job_id=job.id, organization_id=job.organization_id)

    db_session.refresh(job)
    error = f"UrlRejected: {message}"
    assert calls == [(URL, None, None, True)]
    assert result == {"status": "error", "error": error}
    assert job.error_message == error
    assert job.status == expected_status
    assert job.attempts == 1
    assert (job.completed_at is None) is retryable
    assert "result" not in job.payload
    if with_baseline:
        assert job.payload["refresh_baseline"] == baseline
        assert job.payload["http_validation"]["force_unconditional"] is True
        assert job.payload["refresh_check"] == {
            "state": state,
            "http_status": http_status,
            "error": message[:500],
        }
    else:
        assert "http_validation" not in job.payload
        assert "refresh_check" not in job.payload


def test_completed_job_is_not_claimed_again(db_session, url_job, fetch_calls):
    job, _ = url_job
    job.status = SyncJobStatus.SUCCEEDED
    job.attempts = 1
    completed_at = datetime.now(timezone.utc)
    job.completed_at = completed_at
    db_session.commit()

    result = ingestion_job_service.run_ingestion_job(db_session, job_id=job.id, organization_id=job.organization_id)

    db_session.refresh(job)
    assert result == {"status": "skipped", "reason": "job already terminal or missing"}
    assert job.status == SyncJobStatus.SUCCEEDED
    assert job.attempts == 1
    assert job.completed_at == completed_at
    assert fetch_calls == []
