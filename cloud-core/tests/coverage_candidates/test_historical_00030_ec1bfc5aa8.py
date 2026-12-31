import hashlib
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.v1 import documents
from app.ingestion import storage
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import DocumentConversionStatus, SyncJobStatus
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.security import rate_limit
from app.services import ingestion_job_service


ORIGINAL = b'First line.\nSecond line.\n'
DIFFERENT = b'Different document content.\n'


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Replace the conftest Redis cleanup and disable request-time Redis access.
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def original_store(monkeypatch, tmp_path):
    root = tmp_path / 'originals'
    monkeypatch.setattr(storage, '_store', storage.OriginalSourceStore(root=root))
    return root


@pytest.fixture
def dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr(documents.ingest_document_job, 'delay', calls.append)
    return calls


@pytest.fixture
def upload_source(client, register_org, original_store, dispatched):
    org = register_org()
    response = client.post(
        '/api/v1/sources',
        json={'source_type': 'scientific_paper', 'title': 'Upload regression source'},
        headers=org['headers'],
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()['id']), UUID(org['organization']['id']), org['headers']


def _upload(client, upload_source, content=ORIGINAL, filename='original.txt', **form):
    source_id, _, headers = upload_source
    return client.post(
        '/api/v1/documents/upload',
        data={'source_id': str(source_id), **form},
        files={'file': (filename, content, 'application/octet-stream')},
        headers=headers,
    )


def _error(response, status, code, message):
    assert response.status_code == status, response.text
    error = response.json()['error']
    assert error['code'] == code
    assert message in error['message']


def _accepted(response, *, created, content=ORIGINAL):
    assert response.status_code == 202, response.text
    body = response.json()
    assert body['job_created'] is created
    assert body['status'] == 'queued'
    assert body['source_hash'] == hashlib.sha256(content).hexdigest()
    assert body['storage_path_recorded'] is True
    assert body['status_url'] == f"/api/v1/documents/ingestion-jobs/{body['job_id']}"
    return body


def _row_ids(db_session, upload_source):
    _, organization_id, _ = upload_source
    return tuple(
        set(db_session.scalars(select(model.id).where(model.organization_id == organization_id)))
        for model in (Document, DocumentConversion, SyncJob)
    )


def _ids_from_response(body):
    return tuple({UUID(body[field])} for field in ('document_id', 'conversion_id', 'job_id'))


@pytest.mark.parametrize(
    'content,filename,form,status,code,message',
    [
        (ORIGINAL, 'original.txt', {'ocr_languages': 'english words'}, 422, 'VALIDATION_ERROR', 'OCR languages'),
        (b'', 'original.txt', {}, 422, 'VALIDATION_ERROR', 'File is empty'),
        (ORIGINAL, 'original', {}, 422, 'VALIDATION_ERROR', 'File has no extension'),
        (ORIGINAL, 'original.exe', {}, 415, 'HTTP_ERROR', 'is not accepted'),
        (ORIGINAL, 'original.pdf', {}, 422, 'VALIDATION_ERROR', 'File content does not match'),
    ],
)
def test_upload_rejects_invalid_input_without_persisting(
    client, upload_source, db_session, original_store, dispatched,
    content, filename, form, status, code, message,
):
    _error(_upload(client, upload_source, content, filename, **form), status, code, message)
    assert _row_ids(db_session, upload_source) == (set(), set(), set())
    assert not any(path.is_file() for path in original_store.rglob('*'))
    assert dispatched == []


def test_upload_rejects_an_ownerless_source(client, upload_source, db_session, dispatched):
    source = db_session.get(Source, upload_source[0])
    source.owner_user_id = None
    db_session.commit()

    _error(_upload(client, upload_source), 404, 'NOT_FOUND', 'Source not found')
    assert _row_ids(db_session, upload_source) == (set(), set(), set())
    assert dispatched == []


def test_upload_rejects_an_ownerless_source_returned_by_lookup(
    client, upload_source, db_session, original_store, dispatched, monkeypatch,
):
    source_id, organization_id, _ = upload_source
    source = db_session.get(Source, source_id)
    owner_id = source.owner_user_id
    assert owner_id is not None
    source.owner_user_id = None
    db_session.commit()

    def return_ownerless_source(db, *, source_id, organization_id, user_id):
        assert db is db_session
        assert source_id == source.id
        assert organization_id == source.organization_id
        assert user_id == owner_id
        return source

    monkeypatch.setattr(documents.source_service, 'get_source_or_404', return_ownerless_source)
    response = _upload(client, upload_source, ocr_languages='english words')

    _error(response, 404, 'NOT_FOUND', 'Source not found')
    assert source.organization_id == organization_id
    assert source.owner_user_id is None
    assert _row_ids(db_session, upload_source) == (set(), set(), set())
    assert not any(path.is_file() for path in original_store.rglob('*'))
    assert dispatched == []


@pytest.mark.parametrize('key', [None, 'repeat-upload'])
def test_duplicate_upload_reuses_one_document_conversion_and_job(
    client, upload_source, db_session, dispatched, key,
):
    form = {'idempotency_key': key} if key else {}
    first = _accepted(_upload(client, upload_source, **form), created=True)
    second = _accepted(_upload(client, upload_source, filename='renamed.txt', **form), created=False)

    assert _ids_from_response(second) == _ids_from_response(first)
    assert _row_ids(db_session, upload_source) == _ids_from_response(first)
    assert dispatched == [first['job_id']]


def test_explicit_upload_key_rejects_different_content_before_persisting(
    client, upload_source, db_session, original_store, dispatched,
):
    first = _accepted(_upload(client, upload_source, idempotency_key='same-key'), created=True)
    response = _upload(client, upload_source, DIFFERENT, idempotency_key='same-key')

    _error(response, 409, 'CONFLICT', 'Idempotency key was already used for different content.')
    assert _row_ids(db_session, upload_source) == _ids_from_response(first)
    assert [path.read_bytes() for path in original_store.rglob('*.txt')] == [ORIGINAL]
    assert dispatched == [first['job_id']]


def test_upload_remains_retrievable_when_broker_dispatch_fails(
    client, upload_source, db_session, dispatched, monkeypatch, caplog,
):
    def unavailable(job_id):
        dispatched.append(job_id)
        raise ConnectionError('test broker unavailable')

    monkeypatch.setattr(documents.ingest_document_job, 'delay', unavailable)
    body = _accepted(_upload(client, upload_source, ocr_languages=' eng+fas ', enable_ocr='false'), created=True)
    job = db_session.get(SyncJob, UUID(body['job_id']))
    conversion = db_session.get(DocumentConversion, UUID(body['conversion_id']))

    assert job.status == SyncJobStatus.QUEUED
    assert job.document_id == conversion.document_id == UUID(body['document_id'])
    assert job.payload['ocr_languages'] == 'eng+fas'
    assert job.payload['enable_ocr'] is False
    assert conversion.conversion_status == DocumentConversionStatus.PENDING
    assert Path(conversion.storage_path).read_bytes() == ORIGINAL
    assert _row_ids(db_session, upload_source) == _ids_from_response(body)
    assert dispatched == [body['job_id']]
    assert f"ingestion enqueue failed for job {body['job_id']}" in caplog.text
    status = client.get(body['status_url'], headers=upload_source[2])
    assert status.status_code == 200, status.text
    assert status.json()['status'] == 'queued'


@pytest.mark.parametrize(
    'key,attempted_content,conflict',
    [
        (None, ORIGINAL, False),
        ('racing-key', ORIGINAL, False),
        ('racing-key', DIFFERENT, True),
    ],
)
def test_upload_recovers_after_integrity_error_when_a_winner_exists(
    client, upload_source, db_session, dispatched, monkeypatch, key, attempted_content, conflict,
):
    form = {'idempotency_key': key} if key else {}
    winner = _accepted(_upload(client, upload_source, **form), created=True)
    real_lookup = ingestion_job_service.find_existing_ingestion_job
    lookup_results = []

    def miss_preflight_then_find_winner(*args, **kwargs):
        result = real_lookup(*args, **kwargs) if lookup_results else None
        lookup_results.append(result.id if result is not None else None)
        return result

    def lose_insert(db, *, document_id, conversion_id, **kwargs):
        assert db.get(Document, document_id) is not None
        assert db.get(DocumentConversion, conversion_id) is not None
        raise IntegrityError('insert ingestion job', None, RuntimeError('simulated unique-key race'))

    monkeypatch.setattr(ingestion_job_service, 'find_existing_ingestion_job', miss_preflight_then_find_winner)
    monkeypatch.setattr(ingestion_job_service, 'create_ingestion_job', lose_insert)
    response = _upload(client, upload_source, attempted_content, **form)

    if conflict:
        _error(response, 409, 'CONFLICT', 'Idempotency key was already used for different content.')
    else:
        reused = _accepted(response, created=False)
        assert _ids_from_response(reused) == _ids_from_response(winner)
    assert lookup_results == [None, UUID(winner['job_id'])]
    assert _row_ids(db_session, upload_source) == _ids_from_response(winner)
    assert dispatched == [winner['job_id']]


def test_upload_rolls_back_and_reraises_integrity_error_without_a_winner(
    client, upload_source, db_session, dispatched, monkeypatch,
):
    failure = IntegrityError('insert ingestion job', None, RuntimeError('simulated insert failure'))

    def fail_insert(db, *, document_id, conversion_id, **kwargs):
        assert db.get(Document, document_id) is not None
        assert db.get(DocumentConversion, conversion_id) is not None
        raise failure

    monkeypatch.setattr(ingestion_job_service, 'create_ingestion_job', fail_insert)
    with pytest.raises(IntegrityError) as caught:
        _upload(client, upload_source)

    assert caught.value is failure
    assert _row_ids(db_session, upload_source) == (set(), set(), set())
    assert dispatched == []


def test_upload_does_not_dispatch_when_job_creation_reuses_an_existing_job(
    client, upload_source, db_session, dispatched, monkeypatch,
):
    winner = _accepted(_upload(client, upload_source), created=True)
    # Model a job becoming visible between the route lookup and the service lookup.
    monkeypatch.setattr(ingestion_job_service, 'find_existing_ingestion_job', lambda *args, **kwargs: None)
    reused = _accepted(_upload(client, upload_source), created=False)

    assert _ids_from_response(reused) == _ids_from_response(winner)
    assert _row_ids(db_session, upload_source)[2] == {UUID(winner['job_id'])}
    assert dispatched == [winner['job_id']]
