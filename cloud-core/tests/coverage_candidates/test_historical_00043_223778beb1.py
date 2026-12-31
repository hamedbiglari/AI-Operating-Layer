"""Database-backed regression tests for manual document ingestion retry."""

import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.api.v1 import documents
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.sync_job import SyncJob
from app.security import rate_limit
from app.services import ingestion_job_service


JOBS_URL = '/api/v1/documents/ingestion-jobs'
ORIGINAL_ERROR = 'Original ingestion failed'
ORIGINAL_START = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
ORIGINAL_COMPLETION = datetime(2026, 1, 1, 13, tzinfo=timezone.utc)
TEXT = b'First line.\nSecond line.\n'


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Use the limiter's no-Redis path when register_org exercises registration.
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def make_job(db_session):
    def create(org, status):
        job = SyncJob(
            organization_id=UUID(org['organization']['id']),
            owner_user_id=UUID(org['user']['id']),
            job_type=SyncJobType.DOCUMENT_INGESTION,
            status=status,
            payload={},
            attempts=3,
            error_message=ORIGINAL_ERROR,
            started_at=ORIGINAL_START,
            completed_at=ORIGINAL_COMPLETION,
            idempotency_key=str(uuid4()),
        )
        db_session.add(job)
        db_session.flush()
        return job

    return create


@pytest.fixture
def enqueue(monkeypatch):
    calls = []
    monkeypatch.setattr(documents.ingest_document_job, 'delay', calls.append)
    return calls


def _retry(client, org, job_id):
    return client.post(f'{JOBS_URL}/{job_id}/retry', headers=org['headers'])


def _audit_entries(db_session, job_id):
    return db_session.scalars(
        select(AuditLog).where(
            AuditLog.resource_id == job_id,
            AuditLog.action == 'ingestion_job.manual_retry',
        )
    ).all()






def test_retry_returns_current_status_without_enqueuing_when_service_reports_no_dispatch(
    client, register_org, db_session, make_job, enqueue, monkeypatch
):
    org = register_org()
    job = make_job(org, SyncJobStatus.QUEUED)
    job_id = job.id
    calls = []

    # The current service raises for queued jobs. Exercise the route's
    # no-dispatch contract with a persisted job and a controlled service result.
    def no_dispatch(db, *, job_id, organization_id, actor_user_id, can_access_all):
        calls.append((job_id, organization_id, actor_user_id))
        persisted_job = ingestion_job_service.get_job(
            db,
            job_id=job_id,
            organization_id=organization_id,
            user_id=actor_user_id,
            can_access_all=can_access_all,
        )
        assert persisted_job is not None
        return persisted_job, False

    monkeypatch.setattr(ingestion_job_service, 'retry_job', no_dispatch)
    polled = client.get(f'{JOBS_URL}/{job_id}', headers=org['headers'])
    assert polled.status_code == 200, polled.text

    response = _retry(client, org, job_id)

    assert response.status_code == 200, response.text
    assert response.json() == polled.json()
    assert response.json()['job_id'] == str(job_id)
    assert response.json()['status'] == 'queued'
    assert calls == [(job_id, job.organization_id, job.owner_user_id)]
    assert enqueue == []
    assert _audit_entries(db_session, job_id) == []
