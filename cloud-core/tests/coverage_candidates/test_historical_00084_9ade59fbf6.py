"""Database regressions for web search imports and their persisted inputs."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.enums import SyncJobStatus
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.security import credential_crypto, rate_limit
from app.services import knowledge_web_search_service as search
from app.services import source_refresh, url_ingestion_service


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Replace the suite's Redis cleanup fixture for this module.
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def knowledge(db_session, register_org):
    account = register_org()
    row = KnowledgeObject(
        organization_id=UUID(account['organization']['id']),
        owner_user_id=UUID(account['user']['id']),
        canonical_name='Source import regression',
        slug='source-import-regression',
        object_type='topic',
    )
    db_session.add(row)
    db_session.flush()
    return row


def _run(db, knowledge, *, provider='brave', options=None):
    run = KnowledgeWebSearchRun(
        organization_id=knowledge.organization_id,
        owner_user_id=knowledge.owner_user_id,
        knowledge_object_id=knowledge.id,
        mode='manual_update',
        provider=provider,
        status='completed',
        search_lang='en',
        refresh_options=options or {},
    )
    db.add(run)
    db.flush()
    return run


def _source(db, run, url, *, archived_at=None):
    source = Source(
        organization_id=run.organization_id,
        owner_user_id=run.owner_user_id,
        source_type='website',
        title='Saved web source',
        url=url,
        archived_at=archived_at,
    )
    db.add(source)
    db.flush()
    return source


def _result(db, run, url, position, *, source=None, selected=True, status='not_imported'):
    row = KnowledgeWebSearchResult(
        organization_id=run.organization_id,
        run_id=run.id,
        source_id=source.id if source is not None else None,
        url=url,
        normalized_url=search.normalize_url(url),
        url_hash=search.url_hash(url),
        position=position,
        title=f'Result {position}',
        matched_queries=['source query'],
        comparison_state='already_saved' if source is not None else 'new',
        selected=selected,
        import_status=status,
    )
    db.add(row)
    db.flush()
    return row


def _import(db, run):
    return search.import_selected(db, run=run, actor_user_id=run.owner_user_id)


def _item(result, job, *, created):
    return {
        'result_id': str(result.id),
        'source_id': job.payload['source_id'],
        'job_id': str(job.id),
        'created': created,
    }


@pytest.mark.parametrize('authorized, strict', [(True, False), (False, None)])
def test_saved_url_import_reuses_live_source_and_rejects_stale_links(
    db_session, knowledge, authorized, strict,
):
    db = db_session
    schedule_id = str(uuid4())
    expires = '2030-01-02T03:04:05+00:00'
    options = {
        'schedule_id': schedule_id,
        'auto_process_authorized': authorized,
        'authorization_expires_at': expires,
    }
    if strict is not None:
        options['strict_exhaustive'] = strict
    run = _run(db, knowledge, provider=source_refresh.PROVIDER, options=options)
    live = _source(db, run, 'https://refresh.example.org/live')
    archived = _source(
        db, run, 'https://refresh.example.org/archived',
        archived_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    archived_result = _result(db, run, archived.url, 1, source=archived)
    # The live URL appears in the batch, so this row's source ID resolves even
    # though its saved URL no longer matches the source's current URL.
    stale_result = _result(db, run, 'https://refresh.example.org/old', 2, source=live)
    live_result = _result(db, run, live.url, 3, source=live)
    failed_result = _result(db, run, 'https://refresh.example.org/failed', 4, status='failed')

    outcome = _import(db, run)

    for row in (archived_result, stale_result, live_result, failed_result):
        db.refresh(row)
    assert live_result.import_status == 'queued'
    assert live_result.source_id == live.id
    assert live_result.import_error is None
    job = db.get(SyncJob, live_result.ingestion_job_id)
    assert job is not None
    assert outcome == {
        'items': [_item(live_result, job, created=True)],
        'queued_count': 1,
        'attempted_count': 3,
        'remaining_count': 0,
        'rejected_count': 2,
        'batch_limit': search.MAX_IMPORT_BATCH,
    }
    assert job.organization_id == run.organization_id
    assert job.owner_user_id == run.owner_user_id
    assert job.status == SyncJobStatus.QUEUED
    assert job.payload['source_id'] == str(live.id)
    assert job.payload['normalized_url'] == live.url
    assert job.payload['language'] == run.search_lang
    assert job.payload['refresh_baseline'] == {}
    assert job.payload['strict_exhaustive'] is (True if strict is None else strict)
    if authorized:
        assert job.payload['refresh_schedule_id'] == schedule_id
        assert job.payload['refresh_authorization_expires_at'] == expires
    else:
        assert 'refresh_schedule_id' not in job.payload
        assert 'refresh_authorization_expires_at' not in job.payload
    for row, original_source in ((archived_result, archived), (stale_result, live)):
        assert row.import_status == 'rejected'
        assert row.import_error == 'Source changed or is no longer available.'
        assert row.source_id == original_source.id
        assert row.ingestion_job_id is None
    assert failed_result.import_status == 'failed'
    assert failed_result.ingestion_job_id is None
    assert set(db.scalars(select(Source.id).where(Source.organization_id == run.organization_id))) == {
        live.id, archived.id,
    }
    assert list(db.scalars(select(SyncJob.id).where(SyncJob.organization_id == run.organization_id))) == [job.id]
    assert _import(db, run) == {
        'items': [],
        'queued_count': 0,
        'attempted_count': 0,
        'remaining_count': 0,
        'rejected_count': 2,
        'message': 'No selected, importable results remain.',
    }


def test_saved_url_import_reuses_existing_job_without_replacing_baseline(db_session, knowledge):
    db = db_session
    run = _run(db, knowledge, provider=source_refresh.PROVIDER, options={'strict_exhaustive': True})
    source = _source(db, run, 'https://refresh.example.org/existing-job')
    result = _result(db, run, source.url, 1, source=source)
    job, created = url_ingestion_service.create_url_ingestion_job(
        db,
        organization_id=run.organization_id,
        source_id=source.id,
        owner_user_id=run.owner_user_id,
        url=source.url,
        title=result.title,
        language='fa',
        idempotency_key=f'knowledge-web-search:{run.id}:{result.id}',
    )
    assert created is True
    original_payload = {
        **job.payload,
        'refresh_baseline': {'language': 'fa', 'etag': 'previous-fetch'},
        'strict_exhaustive': False,
    }
    job.payload = dict(original_payload)
    db.flush()

    outcome = _import(db, run)

    db.refresh(job)
    db.refresh(result)
    assert outcome['items'] == [_item(result, job, created=False)]
    assert outcome['queued_count'] == 1
    assert result.ingestion_job_id == job.id
    assert result.source_id == source.id
    assert result.import_status == 'queued'
    assert job.payload == original_payload
    assert list(db.scalars(select(SyncJob.id).where(SyncJob.organization_id == run.organization_id))) == [job.id]


def test_import_selected_creates_pdf_job_and_syncs_terminal_worker_failure(db_session, knowledge):
    db = db_session
    run = _run(db, knowledge)
    bad = _result(db, run, 'file:///local/report', 1)
    pdf = _result(db, run, 'https://Reports.example.org:443/report.PDF?edition=2#page', 2)
    ignored = _result(db, run, 'https://reports.example.org/ignored', 3, selected=False)

    outcome = _import(db, run)

    for row in (bad, pdf, ignored):
        db.refresh(row)
    assert outcome['attempted_count'] == 2
    assert outcome['queued_count'] == outcome['rejected_count'] == 1
    assert outcome['remaining_count'] == 0
    assert bad.import_status == 'rejected'
    assert 'Scheme' in bad.import_error
    assert bad.ingestion_job_id is None
    assert ignored.import_status == 'not_imported'
    assert ignored.ingestion_job_id is None
    assert pdf.import_status == 'queued'
    source = db.get(Source, pdf.source_id)
    job = db.get(SyncJob, pdf.ingestion_job_id)
    assert source is not None and job is not None
    assert outcome['items'] == [_item(pdf, job, created=True)]
    assert source.owner_user_id == run.owner_user_id
    assert source.source_type == 'pdf'
    assert source.url == 'https://reports.example.org/report.PDF?edition=2'
    assert source.metadata_['web_search'] == {
        'provider': 'brave',
        'run_id': str(run.id),
        'result_id': str(pdf.id),
        'matched_queries': ['source query'],
    }
    assert job.status == SyncJobStatus.QUEUED
    assert job.payload['source_id'] == str(source.id)
    assert job.payload['kind'] == 'url'
    assert job.payload['normalized_url'] == source.url
    assert job.payload['enable_ocr'] is True
    assert job.payload['ocr_languages'] == 'eng+fas'
    assert 'refresh_baseline' not in job.payload

    job.status = SyncJobStatus.FAILED
    job.error_message = 'fixture fetch failure'
    db.flush()
    assert search.sync_import_status(db, job_id=job.id) == 1
    db.flush()
    db.refresh(pdf)
    assert pdf.import_status == 'failed'
    assert pdf.import_error == 'fixture fetch failure'
    assert search.sync_import_status(db, job_id=job.id) == 0


@pytest.mark.parametrize('secrets', [('abc', 'four'), ('four', 'abc')])
def test_save_credential_creates_and_rotates_one_row(db_session, knowledge, monkeypatch, secrets):
    db = db_session
    org_id = knowledge.organization_id
    monkeypatch.setattr(credential_crypto, 'encrypt', lambda value: f'fixture-ciphertext:{value}')
    credential_id = None
    last_fours = []
    for secret in secrets:
        saved = search.save_credential(
            db, organization_id=org_id, actor_user_id=knowledge.owner_user_id, secret=secret,
        )
        row = db.scalars(select(KnowledgeWebSearchCredential).where(
            KnowledgeWebSearchCredential.organization_id == org_id,
        )).one()
        if credential_id is None:
            credential_id = row.id
        assert row.id == credential_id
        assert row.configured_by_user_id == knowledge.owner_user_id
        assert row.credential_ciphertext == f'fixture-ciphertext:{secret}'
        assert 'credential_ciphertext' not in saved
        assert saved['configured'] is True
        expected_last4 = secret[-4:] if len(secret) >= 4 else None
        assert row.credential_last4 == saved['credential_last4'] == expected_last4
        last_fours.append(expected_last4)

    audit_rows = db.scalars(select(AuditLog).where(
        AuditLog.organization_id == org_id,
        AuditLog.action == 'knowledge_web_search.credential_updated',
    )).all()
    assert len(audit_rows) == 2
    by_last4 = {entry.new_value['credential_last4']: entry for entry in audit_rows}
    # Creation records the event while the new ORM row's generated ID is pending.
    assert by_last4[last_fours[0]].resource_id is None
    assert by_last4[last_fours[1]].resource_id == credential_id
    for entry in audit_rows:
        assert entry.user_id == knowledge.owner_user_id
        assert entry.new_value == {'provider': 'brave', 'credential_last4': entry.new_value['credential_last4']}


def test_refresh_run_snapshots_deduplicated_prior_urls_across_flush_boundary(
    db_session, knowledge, monkeypatch,
):
    db = db_session
    base_url = 'https://snapshot.example.org/page'
    sources = [
        Source(
            organization_id=knowledge.organization_id,
            owner_user_id=knowledge.owner_user_id,
            source_type='website',
            title=f'Saved page {index}',
            url=f'{base_url}/{index}',
        )
        for index in range(501)
    ]
    duplicate = Source(
        organization_id=knowledge.organization_id,
        owner_user_id=knowledge.owner_user_id,
        source_type='website',
        title='Duplicate of the first page',
        url='https://Snapshot.example.org:443/page/0#section',
    )
    db.add_all([*sources, duplicate])
    db.flush()
    ordered_sources = [*sources[:500], duplicate, sources[500]]

    def prior_urls(session, organization_id, user_id, knowledge_id):
        assert session is db
        assert (organization_id, user_id, knowledge_id) == (
            knowledge.organization_id, knowledge.owner_user_id, knowledge.id,
        )
        return (
            SimpleNamespace(id=source.id, url=source.url, title=source.title)
            for source in ordered_sources
        )

    monkeypatch.setattr(source_refresh, 'prior_urls', prior_urls)
    run = search.refresh_run(
        db, knowledge.id, knowledge.owner_user_id, knowledge.organization_id,
        strict_exhaustive=False,
    )
    rows = db.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.run_id == run.id,
    ).order_by(KnowledgeWebSearchResult.position)).all()
    assert run.provider == source_refresh.PROVIDER
    assert run.status == 'completed'
    assert run.refresh_options == {'strict_exhaustive': False}
    assert run.result_count == run.already_saved_count == len(rows) == 501
    assert [row.position for row in rows] == list(range(1, 502))
    assert [row.source_id for row in rows] == [source.id for source in sources]
    assert [row.normalized_url for row in rows] == [source.url for source in sources]
    assert all(row.selected and row.comparison_state == 'already_saved' for row in rows)
