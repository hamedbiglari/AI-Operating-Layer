import logging
import socket
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.v1 import documents
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.sync_job import SyncJob
from app.security import rate_limit


URL = 'https://Example.test:443/article?edition=2#section'
NORMALIZED_URL = 'https://example.test/article?edition=2'
QUEUE_ACTION = 'document.url_ingestion_queued'
TEXT = b'First line.\nSecond line.\n'


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Override the shared Redis cleanup fixture for this module. The limiter
    # uses its built-in no-Redis path when these routes are called.
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def enqueue(monkeypatch):
    delay = Mock()
    monkeypatch.setattr(documents.ingest_document_job, 'delay', delay)
    return delay


@pytest.fixture
def source_request(client, register_org, enqueue):
    headers = register_org()['headers']
    response = client.post(
        '/api/v1/sources',
        headers=headers,
        json={'source_type': 'web_page', 'title': 'URL ingestion regression'},
    )
    assert response.status_code == 201, response.text
    return headers, response.json()['id']


def _ingest(client, source_request, **overrides):
    headers, source_id = source_request
    body = {'source_id': source_id, 'url': URL}
    body.update(overrides)
    return client.post('/api/v1/documents/ingest-url', headers=headers, json=body)


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    error = response.json()['error']
    assert error['code'] == code
    assert message in error['message']


def _job_ids(db):
    return set(db.scalars(select(SyncJob.id)))


def _queue_audits(db, job_id):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.action == QUEUE_ACTION,
            AuditLog.resource_type == 'sync_job',
            AuditLog.resource_id == job_id,
        )
    ).all()


def test_invalid_url_ocr_languages_are_rejected_before_job_creation(
    client, source_request, db_session, enqueue,
):
    before = _job_ids(db_session)
    response = _ingest(client, source_request, ocr_languages='eng,fas')
    _assert_error(response, 422, 'VALIDATION_ERROR', 'OCR languages must be tesseract codes')
    assert _job_ids(db_session) == before
    enqueue.assert_not_called()


def test_url_ingestion_defensively_rejects_an_ownerless_source(
    client, source_request, db_session, enqueue, monkeypatch,
):
    # The real lookup filters by the authenticated owner, so a NULL owner
    # cannot naturally reach this guard. Supply the boundary value directly.
    lookup = Mock(return_value=SimpleNamespace(owner_user_id=None))
    monkeypatch.setattr(documents.source_service, 'get_source_or_404', lookup)
    before = _job_ids(db_session)
    response = _ingest(client, source_request)
    _assert_error(response, 404, 'NOT_FOUND', 'Source not found')
    lookup.assert_called_once()
    assert lookup.call_args.kwargs['source_id'] == UUID(source_request[1])
    assert _job_ids(db_session) == before
    enqueue.assert_not_called()


def test_url_ingestion_retries_after_integrity_error_and_reuses_job(
    client, source_request, db_session, enqueue, monkeypatch,
):
    first = _ingest(client, source_request, idempotency_key='same-article')
    assert first.status_code == 202, first.text
    original = first.json()
    assert original['job_created'] is True
    job_id = UUID(original['job_id'])
    before = _job_ids(db_session)
    enqueue.reset_mock()

    create_job = documents.url_ingestion_service.create_url_ingestion_job
    rollback = db_session.rollback
    events = []
    arguments = []

    def fail_once(db, **kwargs):
        events.append('create')
        arguments.append(kwargs)
        if len(arguments) == 1:
            raise IntegrityError(None, None, RuntimeError('simulated competing insert'))
        return create_job(db, **kwargs)

    def track_rollback():
        events.append('rollback')
        return rollback()

    monkeypatch.setattr(documents.url_ingestion_service, 'create_url_ingestion_job', fail_once)
    monkeypatch.setattr(db_session, 'rollback', track_rollback)

    response = _ingest(client, source_request, idempotency_key='same-article')
    assert response.status_code == 202, response.text
    assert response.json() == {**original, 'job_created': False}
    assert events == ['create', 'rollback', 'create']
    assert arguments[0] == arguments[1]
    assert _job_ids(db_session) == before
    assert sorted(entry.new_value['job_created'] for entry in _queue_audits(db_session, job_id)) == [False, True]
    enqueue.assert_not_called()


def test_url_ingestion_rejects_key_reuse_for_a_different_url(
    client, source_request, db_session, enqueue,
):
    first = _ingest(client, source_request, idempotency_key='fixed-key')
    assert first.status_code == 202, first.text
    job_id = UUID(first.json()['job_id'])
    before = _job_ids(db_session)
    response = _ingest(
        client, source_request,
        url='https://example.test/article?edition=3', idempotency_key='fixed-key',
    )
    _assert_error(response, 409, 'CONFLICT', 'Idempotency key was already used for a different URL.')
    assert _job_ids(db_session) == before
    assert db_session.get(SyncJob, job_id).payload['normalized_url'] == NORMALIZED_URL
    assert len(_queue_audits(db_session, job_id)) == 1
    enqueue.assert_called_once_with(str(job_id))


def test_url_job_stays_queued_and_audited_when_dispatch_fails(
    client, source_request, db_session, enqueue, monkeypatch, caplog,
):
    def unexpected_dns(*args, **kwargs):
        pytest.fail('The ingestion request attempted DNS resolution')

    monkeypatch.setattr(socket, 'getaddrinfo', unexpected_dns)
    enqueue.side_effect = RuntimeError('broker unavailable in regression test')
    with caplog.at_level(logging.WARNING, logger=documents.__name__):
        response = _ingest(client, source_request, ocr_languages=' eng+fas ')

    assert response.status_code == 202, response.text
    body = response.json()
    job_id = UUID(body['job_id'])
    assert body['job_created'] is True
    assert body['status'] == 'queued'
    assert body['job_type'] == 'document_ingestion'
    assert body['document_id'] is None
    assert body['conversion_id'] is None
    assert body['storage_path_recorded'] is False
    assert body['status_url'] == f'/api/v1/documents/ingestion-jobs/{job_id}'
    enqueue.assert_called_once_with(str(job_id))

    job = db_session.get(SyncJob, job_id, populate_existing=True)
    assert job is not None
    assert job.status.value == 'queued'
    assert job.payload['source_id'] == source_request[1]
    assert job.payload['url'] == URL
    assert job.payload['normalized_url'] == NORMALIZED_URL
    assert job.payload['ocr_languages'] == 'eng+fas'
    audit, = _queue_audits(db_session, job_id)
    assert audit.organization_id == job.organization_id
    assert audit.user_id == job.owner_user_id
    assert audit.new_value == {'normalized_url': NORMALIZED_URL, 'job_created': True}
    assert any(
        record.name == documents.__name__
        and 'url ingestion enqueue failed' in record.getMessage()
        and str(job_id) in record.getMessage()
        and 'broker unavailable in regression test' in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize(
    ('data', 'filename', 'form', 'status', 'code', 'message'),
    [
        (TEXT, 'original.txt', {'ocr_languages': 'eng,fas'}, 422, 'VALIDATION_ERROR', 'OCR languages'),
        (b'', 'original.txt', {}, 422, 'VALIDATION_ERROR', 'File is empty'),
        (TEXT, 'original', {}, 422, 'VALIDATION_ERROR', 'File has no extension'),
        (TEXT, 'original.exe', {}, 415, 'HTTP_ERROR', 'is not accepted'),
        (TEXT, 'original.pdf', {}, 422, 'VALIDATION_ERROR', 'File content does not match'),
    ],
)
def test_upload_rejects_invalid_input_without_persisting(
    client, source_request, db_session, enqueue, data, filename, form, status, code, message,
):
    headers, source_id = source_request
    jobs_before = _job_ids(db_session)
    documents_before = set(db_session.scalars(select(Document.id)))
    response = client.post(
        '/api/v1/documents/upload',
        headers=headers,
        data={'source_id': source_id, **form},
        files={'file': (filename, data, 'application/octet-stream')},
    )
    _assert_error(response, status, code, message)
    assert _job_ids(db_session) == jobs_before
    assert set(db_session.scalars(select(Document.id))) == documents_before
    enqueue.assert_not_called()
