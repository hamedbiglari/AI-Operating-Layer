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


JOBS_URL = '/api/v1/documents/ingestion-jobs'
ORIGINAL_ERROR = 'Original ingestion failed'
ORIGINAL_START = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
ORIGINAL_COMPLETION = datetime(2026, 1, 1, 13, tzinfo=timezone.utc)
TEXT = b'First line.\nSecond line.\n'


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Override the suite's Redis cleanup fixture and use the limiter's
    # no-Redis path when register_org exercises the real registration API.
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


@pytest.mark.parametrize('initial_status', [SyncJobStatus.FAILED, SyncJobStatus.DEAD_LETTER])
def test_retry_requeues_existing_job_once(client, register_org, db_session, make_job, enqueue, initial_status):
    org = register_org()
    job = make_job(org, initial_status)
    job_id = job.id
    idempotency_key = job.idempotency_key

    response = _retry(client, org, job_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body['job_id'] == str(job_id)
    assert body['status'] == 'queued'
    assert body['attempts'] == 3
    assert body['error_message'] == ORIGINAL_ERROR
    assert body['started_at'] is None
    assert body['completed_at'] is None
    assert enqueue == [str(job_id)]

    db_session.refresh(job)
    assert job.status == SyncJobStatus.QUEUED
    assert job.attempts == 3
    assert job.error_message == ORIGINAL_ERROR
    assert job.started_at is None
    assert job.completed_at is None
    assert job.idempotency_key == idempotency_key
    assert db_session.scalars(
        select(SyncJob.id).where(SyncJob.organization_id == job.organization_id)
    ).all() == [job_id]

    repeated = _retry(client, org, job_id)
    assert repeated.status_code == 409, repeated.text
    assert repeated.json()['error']['message'] == 'Job is queued; only a failed job can be retried.'
    assert enqueue == [str(job_id)]
    audit, = _audit_entries(db_session, job_id)
    assert audit.organization_id == job.organization_id
    assert audit.user_id == UUID(org['user']['id'])
    assert audit.resource_type == 'sync_job'
    assert audit.new_value == {'attempts_before_retry': 3}


def test_retry_keeps_queued_job_when_broker_is_unavailable(
    client, register_org, db_session, make_job, monkeypatch, caplog
):
    org = register_org()
    job = make_job(org, SyncJobStatus.FAILED)
    job_id = job.id
    calls = []

    def unavailable(job_id_arg):
        calls.append(job_id_arg)
        raise ConnectionError('broker unavailable')

    monkeypatch.setattr(documents.ingest_document_job, 'delay', unavailable)
    with caplog.at_level(logging.WARNING, logger=documents.__name__):
        response = _retry(client, org, job_id)

    assert response.status_code == 200, response.text
    polled = client.get(f'{JOBS_URL}/{job_id}', headers=org['headers'])
    assert polled.status_code == 200, polled.text
    assert polled.json() == response.json()
    assert response.json()['status'] == 'queued'
    assert calls == [str(job_id)]
    assert any(
        f'manual retry enqueue failed for job {job_id}: broker unavailable' in record.getMessage()
        for record in caplog.records
    )
    db_session.refresh(job)
    assert job.status == SyncJobStatus.QUEUED
    assert job.error_message == ORIGINAL_ERROR
    assert len(_audit_entries(db_session, job_id)) == 1


@pytest.mark.parametrize('initial_status', [
    SyncJobStatus.QUEUED,
    SyncJobStatus.RUNNING,
    SyncJobStatus.RETRYING,
    SyncJobStatus.SUCCEEDED,
    SyncJobStatus.CANCELLED,
])
def test_retry_rejects_ineligible_status_without_mutating_job(
    client, register_org, db_session, make_job, enqueue, initial_status
):
    org = register_org()
    job = make_job(org, initial_status)

    response = _retry(client, org, job.id)

    assert response.status_code == 409, response.text
    assert response.json()['error'] == {
        'code': 'CONFLICT',
        'message': f'Job is {initial_status.value}; only a failed job can be retried.',
    }
    db_session.refresh(job)
    assert job.status == initial_status
    assert job.attempts == 3
    assert job.error_message == ORIGINAL_ERROR
    assert job.started_at == ORIGINAL_START
    assert job.completed_at == ORIGINAL_COMPLETION
    assert _audit_entries(db_session, job.id) == []
    assert enqueue == []


def test_retry_hides_foreign_job_as_missing(client, register_org, db_session, make_job, enqueue):
    caller = register_org()
    job = make_job(register_org(), SyncJobStatus.FAILED)

    missing = _retry(client, caller, uuid4())
    foreign = _retry(client, caller, job.id)

    assert missing.status_code == foreign.status_code == 404
    assert missing.json()['error'] == foreign.json()['error'] == {
        'code': 'NOT_FOUND',
        'message': 'Ingestion job not found',
    }
    db_session.refresh(job)
    assert job.status == SyncJobStatus.FAILED
    assert _audit_entries(db_session, job.id) == []
    assert enqueue == []


@pytest.mark.parametrize(('payload', 'filename', 'form', 'status_code', 'message'), [
    (TEXT, 'original.txt', {'ocr_languages': 'invalid!'}, 422, 'OCR languages'),
    (b'', 'original.txt', {}, 422, 'File is empty'),
    (TEXT, 'original', {}, 422, 'File has no extension'),
    (TEXT, 'original.exe', {}, 415, 'is not accepted'),
    (TEXT, 'original.pdf', {}, 422, 'File content does not match'),
])
def test_upload_rejects_invalid_input_without_persisting(
    client, register_org, db_session, enqueue, payload, filename, form, status_code, message
):
    org = register_org()
    organization_id = UUID(org['organization']['id'])
    source = client.post(
        '/api/v1/sources',
        json={'source_type': 'scientific_paper', 'title': 'Upload validation fixture'},
        headers=org['headers'],
    )
    assert source.status_code == 201, source.text

    def row_counts():
        return tuple(
            db_session.scalar(select(func.count()).select_from(model).where(
                model.organization_id == organization_id
            ))
            for model in (Document, DocumentConversion, SyncJob)
        )

    before = row_counts()
    response = client.post(
        '/api/v1/documents/upload',
        data={'source_id': source.json()['id'], **form},
        files={'file': (filename, payload, 'application/octet-stream')},
        headers=org['headers'],
    )

    assert response.status_code == status_code, response.text
    assert message in response.json()['error']['message']
    assert row_counts() == before
    assert enqueue == []
