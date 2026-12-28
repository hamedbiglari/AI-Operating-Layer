'''Regression tests for persisted web-search import and refresh outcomes.'''

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.ingestion import url_source
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import (
    DocumentConversionStatus,
    DocumentExtractionStatus,
    SyncJobStatus,
    SyncJobType,
)
from app.models.knowledge_web_search import (
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.services import knowledge_web_search_service as search


@pytest.fixture
def search_run(db_session, client, register_org):
    account = register_org()
    response = client.post(
        '/api/v1/knowledge', headers=account['headers'],
        json={'canonical_name': 'Import status regression', 'object_type': 'topic'},
    )
    assert response.status_code == 201, response.text
    run = KnowledgeWebSearchRun(
        organization_id=UUID(account['organization']['id']),
        owner_user_id=UUID(account['user']['id']),
        knowledge_object_id=UUID(response.json()['id']),
        mode='manual_update', provider='brave', status='completed',
        queries=['import status'], requested_depth=3, country='US', search_lang='en',
    )
    db_session.add(run)
    db_session.flush()
    return run, account['headers']


@pytest.fixture
def source(db_session, client, search_run):
    _, headers = search_run
    response = client.post(
        '/api/v1/sources', headers=headers,
        json={'source_type': 'web_page', 'title': 'Source snapshot',
              'url': 'https://docs.example.invalid/page'},
    )
    assert response.status_code == 201, response.text
    return db_session.get(Source, UUID(response.json()['id']))


def _job(db, run, status, *, payload=None, error=None):
    job = SyncJob(
        organization_id=run.organization_id, owner_user_id=run.owner_user_id,
        job_type=SyncJobType.DOCUMENT_INGESTION, status=status,
        idempotency_key=f'web-search-regression:{uuid4()}',
        payload=payload or {}, error_message=error,
    )
    db.add(job)
    db.flush()
    return job


def _result(db, run, url, *, job=None, source=None, position=1):
    row = KnowledgeWebSearchResult(
        organization_id=run.organization_id, run_id=run.id, url=url,
        normalized_url=search.normalize_url(url), url_hash=search.url_hash(url),
        title=f'Result {position}', position=position, matched_queries=['import status'],
        comparison_state='new', selected=True,
        ingestion_job_id=job.id if job else None,
        source_id=source.id if source else None,
        import_status='queued' if job else 'not_imported',
    )
    db.add(row)
    db.flush()
    return row


def _document(db, source, text, *, created_at, status=DocumentExtractionStatus.EXTRACTED):
    document = Document(
        organization_id=source.organization_id, source_id=source.id,
        title='Snapshot', content=text, content_hash=sha256(text.encode()).hexdigest(),
        language='en', mime_type='text/html', file_size=len(text.encode()),
        extraction_status=status, created_at=created_at,
    )
    db.add(document)
    db.flush()
    return document


def _conversion(db, document, *, raw_hash, version, is_current):
    conversion = DocumentConversion(
        organization_id=document.organization_id, document_id=document.id,
        original_filename='snapshot.html', source_hash=raw_hash,
        source_mime_type='text/html', source_size_bytes=document.file_size,
        converter_name='fixture-parser', converter_version=version, conversion_options={},
        conversion_status=DocumentConversionStatus.SUCCEEDED,
        output_hash=document.content_hash, processing_state='processed', is_current=is_current,
    )
    db.add(conversion)
    db.flush()
    return conversion


@pytest.mark.parametrize('status', [SyncJobStatus.QUEUED, SyncJobStatus.RUNNING, SyncJobStatus.RETRYING])
def test_active_job_leaves_linked_result_queued(db_session, search_run, status):
    run, _ = search_run
    job = _job(db_session, run, status)
    row = _result(db_session, run, 'https://docs.example.invalid/active', job=job)
    assert search.sync_import_status(db_session, job_id=job.id) == 0
    db_session.refresh(row)
    assert (row.import_status, row.import_error) == ('queued', None)


def test_missing_job_and_terminal_job_without_queued_rows_return_zero(db_session, search_run):
    run, _ = search_run
    job = _job(db_session, run, SyncJobStatus.FAILED, error='worker failure')
    finished = _result(db_session, run, 'https://docs.example.invalid/finished', job=job)
    finished.import_status = 'succeeded'
    db_session.flush()

    assert search.sync_import_status(db_session, job_id=uuid4()) == 0
    assert search.sync_import_status(db_session, job_id=job.id) == 0
    db_session.refresh(finished)
    assert (finished.import_status, finished.import_error) == ('succeeded', None)


@pytest.mark.parametrize('outcome', ['missing-document', 'blank-text', 'pending-extraction', 'recheck-without-outcome'])
def test_worker_success_requires_readable_extracted_outcome(db_session, search_run, source, outcome):
    run, _ = search_run
    payload = {}
    if outcome != 'missing-document':
        status = (DocumentExtractionStatus.PENDING if outcome == 'pending-extraction'
                  else DocumentExtractionStatus.EXTRACTED)
        document = _document(
            db_session, source, '  \n' if outcome == 'blank-text' else 'Text available.',
            created_at=datetime.now(timezone.utc), status=status,
        )
        if outcome == 'recheck-without-outcome':
            payload = {'refresh_baseline': {'document_id': str(document.id)}}
        else:
            payload = {'result': {'document_id': str(document.id)}}
    job = _job(db_session, run, SyncJobStatus.SUCCEEDED, payload=payload)
    row = _result(db_session, run, source.url, source=source, job=job)

    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(row)
    db_session.refresh(job)
    assert row.import_status == 'failed'
    assert 'readable text was not extracted' in row.import_error
    assert 'refresh_check' not in job.payload
    assert search.sync_import_status(db_session, job_id=job.id) == 0


def test_regular_success_uses_latest_document_and_clears_error(db_session, search_run, source):
    run, _ = search_run
    now = datetime.now(timezone.utc)
    _document(db_session, source, ' ', created_at=now - timedelta(days=1))
    _document(db_session, source, 'Readable latest version.', created_at=now)
    job = _job(db_session, run, SyncJobStatus.SUCCEEDED)
    row = _result(db_session, run, source.url, job=job, source=source)
    row.import_error = 'Previous attempt failed'
    db_session.flush()

    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(row)
    db_session.refresh(job)
    assert (row.import_status, row.import_error) == ('succeeded', None)
    assert 'refresh_check' not in job.payload


@pytest.mark.parametrize('baseline_kind', ['malformed-id', 'missing-snapshot', 'existing-snapshot'])
def test_refresh_compares_exact_outcome_with_available_baseline(db_session, search_run, source, baseline_kind):
    run, _ = search_run
    now = datetime.now(timezone.utc)
    before_text = 'The limit is five units.'
    after_text = 'The limit is seven units.'
    before = _document(db_session, source, before_text, created_at=now - timedelta(days=1))
    current = _document(db_session, source, after_text, created_at=now)
    _document(db_session, source, 'Unrelated newer version.', created_at=now + timedelta(seconds=1))
    _conversion(db_session, current, raw_hash='b' * 64, version='2', is_current=True)
    if baseline_kind == 'existing-snapshot':
        _conversion(db_session, before, raw_hash='a' * 64, version='1', is_current=False)
        previous_id = str(before.id)
    elif baseline_kind == 'missing-snapshot':
        previous_id = str(uuid4())
    else:
        previous_id = 'invalid-snapshot-id'
    validation = {'status_code': 200, 'etag': 'fixture-etag'}
    job = _job(db_session, run, SyncJobStatus.SUCCEEDED, payload={
        'result': {'document_id': str(current.id)},
        'refresh_baseline': {
            'document_id': previous_id, 'text': before.content_hash, 'raw': 'a' * 64,
            'parser': {'name': 'fixture-parser', 'version': '1', 'options': {}},
        },
        'http_validation': validation,
    })
    row = _result(db_session, run, source.url, job=job, source=source)

    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(row)
    db_session.refresh(job)
    assert (row.import_status, row.import_error) == ('succeeded', None)
    check = job.payload['refresh_check']
    assert check['state'] == 'text_changed'
    assert check['text'] == current.content_hash
    assert check['raw'] == 'b' * 64
    assert check['parser_changed'] is True
    assert check['http_validation'] == validation
    if baseline_kind == 'existing-snapshot':
        modification, = check['text_components']['paragraph']['modified']
        assert modification['before']['text'] == before_text
        assert modification['after']['text'] == after_text
    else:
        assert check['text_components'] == {}
        assert check['artifact_components'] == {}


def test_http_not_modified_requires_full_retrieval(db_session, search_run, source):
    run, _ = search_run
    document = _document(db_session, source, 'Existing readable text.', created_at=datetime.now(timezone.utc))
    validation = {'status_code': 304, 'etag': 'fixture-etag'}
    job = _job(db_session, run, SyncJobStatus.SUCCEEDED, payload={
        'refresh_baseline': {'document_id': str(document.id)},
        'result': {'document_id': str(document.id), 'not_modified': True},
        'http_validation': validation,
    })
    row = _result(db_session, run, source.url, job=job, source=source)

    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(job)
    db_session.refresh(row)
    assert (row.import_status, row.import_error) == ('succeeded', None)
    assert job.payload['refresh_check'] == {
        'state': 'http_not_modified_unverified', 'http_status': 304,
        'full_retrieval_required': True, 'http_validation': validation,
    }


@pytest.mark.parametrize(('status', 'error', 'expected'), [
    pytest.param(SyncJobStatus.DEAD_LETTER, None, 'The source could not be ingested.', id='fallback-error'),
    pytest.param(SyncJobStatus.CANCELLED, 'x' * 1000, 'x' * 1000, id='maximum-stored-error'),
])
def test_terminal_failure_updates_only_linked_queued_results(db_session, search_run, status, error, expected):
    run, _ = search_run
    job = _job(db_session, run, status, error=error)
    other_job = _job(db_session, run, SyncJobStatus.QUEUED)
    first = _result(db_session, run, 'https://docs.example.invalid/first', job=job)
    second = _result(db_session, run, 'https://docs.example.invalid/second', job=job, position=2)
    unrelated = _result(db_session, run, 'https://docs.example.invalid/other', job=other_job, position=3)

    assert search.sync_import_status(db_session, job_id=job.id) == 2
    for row in (first, second):
        db_session.refresh(row)
        assert (row.import_status, row.import_error) == ('failed', expected)
    db_session.refresh(unrelated)
    assert (unrelated.import_status, unrelated.import_error) == ('queued', None)
    assert search.sync_import_status(db_session, job_id=job.id) == 0


def test_rejected_job_marks_linked_queued_results_rejected(db_session, search_run, monkeypatch):
    run, _ = search_run
    job = _job(db_session, run, SyncJobStatus.FAILED, error='Rejected by policy.')
    row = _result(db_session, run, 'https://docs.example.invalid/rejected', job=job)
    proxy = SimpleNamespace(
        status='rejected', payload=job.payload, organization_id=job.organization_id,
        error_message='Rejected by policy.',
    )
    original_get = db_session.get

    def get(model, ident, *args, **kwargs):
        if ident == job.id:
            return proxy
        return original_get(model, ident, *args, **kwargs)

    monkeypatch.setattr(db_session, 'get', get)

    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(row)
    assert (row.import_status, row.import_error) == ('rejected', 'Rejected by policy.')
    assert search.sync_import_status(db_session, job_id=job.id) == 0


def test_unrecognized_terminal_job_status_leaves_queued_rows_untouched(db_session, search_run, monkeypatch):
    run, _ = search_run
    job = _job(db_session, run, SyncJobStatus.FAILED)
    row = _result(db_session, run, 'https://docs.example.invalid/unhandled', job=job)
    handled = {
        'queued', 'running', 'retrying', 'succeeded', 'completed',
        'failed', 'dead_letter', 'cancelled', 'rejected',
    }
    unhandled = next((member for member in SyncJobStatus if member.value not in handled), None)
    if unhandled is not None:
        job.status = unhandled
        db_session.flush()
    else:
        original_get = db_session.get
        proxy = SimpleNamespace(
            status='paused', payload=job.payload, organization_id=job.organization_id,
        )

        def get(model, ident, *args, **kwargs):
            if ident == job.id:
                return proxy
            return original_get(model, ident, *args, **kwargs)

        monkeypatch.setattr(db_session, 'get', get)

    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(row)
    assert (row.import_status, row.import_error) == ('queued', None)


@pytest.mark.parametrize(('first', 'second'), [('abc', 'four'), ('four', 'abc')])
def test_save_credential_creates_and_rotates_one_row(db_session, search_run, monkeypatch, first, second):
    run, _ = search_run
    monkeypatch.setattr(search.credential_crypto, 'encrypt', lambda value: f'fixture-ciphertext-{len(value)}')
    credentials = select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == run.organization_id,
    )
    saved = search.save_credential(
        db_session, organization_id=run.organization_id, actor_user_id=run.owner_user_id, secret=first,
    )
    assert saved['configured'] is True
    assert saved['credential_last4'] == (first if len(first) == 4 else None)
    credential_id = db_session.scalars(credentials).one().id

    rotated = search.save_credential(
        db_session, organization_id=run.organization_id, actor_user_id=run.owner_user_id, secret=second,
    )
    assert rotated['configured'] is True
    assert rotated['credential_last4'] == (second if len(second) == 4 else None)
    credential = db_session.scalars(credentials).one()
    assert credential.id == credential_id
    assert credential.configured_by_user_id == run.owner_user_id
    assert credential.credential_ciphertext == f'fixture-ciphertext-{len(second)}'
    logs = db_session.scalars(select(AuditLog).where(
        AuditLog.organization_id == run.organization_id,
        AuditLog.action == 'knowledge_web_search.credential_updated',
    )).all()
    assert len(logs) == 2
    assert all(log.user_id == run.owner_user_id for log in logs)
    assert {log.resource_id for log in logs} == {None, credential_id}
    assert {log.new_value['credential_last4'] for log in logs} == {None, 'four'}


def test_refresh_run_snapshots_deduplicated_prior_urls_across_flush_boundary(
    db_session, search_run, source, monkeypatch,
):
    run, _ = search_run
    urls = [f'https://docs.example.invalid/snapshot/{index}' for index in range(501)]
    prior = [SimpleNamespace(id=source.id, url=url, title=source.title) for url in urls[:500]]
    prior.append(SimpleNamespace(id=source.id, url=urls[0] + '#same-page', title=source.title))
    prior.append(SimpleNamespace(id=source.id, url=urls[500], title=source.title))
    monkeypatch.setattr(search.refresh, 'prior_urls', lambda *_args: prior)

    refreshed = search.refresh_run(
        db_session, run.knowledge_object_id, run.owner_user_id, run.organization_id, commit=False,
    )
    rows = db_session.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.run_id == refreshed.id,
    ).order_by(KnowledgeWebSearchResult.position)).all()
    assert refreshed.result_count == refreshed.already_saved_count == 501
    assert [row.normalized_url for row in rows] == urls
    assert [row.position for row in rows] == list(range(1, 502))
    assert all(row.selected and row.comparison_state == 'already_saved' for row in rows)


def test_import_selected_creates_pdf_job_and_syncs_terminal_worker_failure(db_session, search_run, monkeypatch):
    run, _ = search_run
    url = 'https://docs.example.invalid/report.pdf'
    row = _result(db_session, run, url)

    def validate_fixture_url(value):
        assert value == url
        return 'docs.example.invalid', 443, '192.0.2.10'

    monkeypatch.setattr(url_source, 'validate_url', validate_fixture_url)
    outcome = search.import_selected(db_session, run=run, actor_user_id=run.owner_user_id)
    assert outcome['queued_count'] == 1
    assert outcome['remaining_count'] == 0
    db_session.refresh(row)
    assert row.import_status == 'queued'
    linked_source = db_session.get(Source, row.source_id)
    job = db_session.get(SyncJob, row.ingestion_job_id)
    assert linked_source.url == url
    assert linked_source.source_type == 'pdf'
    assert linked_source.owner_user_id == run.owner_user_id
    assert job.status == SyncJobStatus.QUEUED
    assert job.payload['kind'] == 'url'
    assert job.payload['normalized_url'] == url
    assert outcome['items'] == [{
        'result_id': str(row.id), 'source_id': str(linked_source.id),
        'job_id': str(job.id), 'created': True,
    }]
    assert search.import_selected(db_session, run=run, actor_user_id=run.owner_user_id)['items'] == []

    job.status = SyncJobStatus.FAILED
    job.error_message = 'Worker could not extract the PDF.'
    db_session.flush()
    assert search.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(row)
    assert (row.import_status, row.import_error) == ('failed', 'Worker could not extract the PDF.')
    assert search.sync_import_status(db_session, job_id=job.id) == 0
