from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID, uuid4

import pytest

from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import SyncJobType
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.models.user import User
from app.services import knowledge_update_tracking as tracking
from app.services import source_refresh as refresh


def _digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def _persist(db, record):
    db.add(record)
    db.flush()
    return record


@pytest.fixture
def refresh_run(db_session, register_org):
    account = register_org()
    owner = db_session.get(User, UUID(account['user']['id']))
    knowledge = _persist(db_session, KnowledgeObject(
        organization_id=owner.organization_id,
        owner_user_id=owner.id,
        canonical_name='Saved URL refresh inventory',
        slug=f'refresh-inventory-{uuid4()}',
        object_type='topic',
    ))
    return _persist(db_session, KnowledgeWebSearchRun(
        organization_id=owner.organization_id,
        owner_user_id=owner.id,
        knowledge_object_id=knowledge.id,
        mode='manual_update',
        provider='saved_urls',
    ))


def _source(db, run, title):
    return _persist(db, Source(
        organization_id=run.organization_id,
        owner_user_id=run.owner_user_id,
        source_type='website',
        title=title,
        url=f'https://example.invalid/sources/{uuid4()}',
    ))


def _document(db, source, title, content, created_at):
    return _persist(db, Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title=title,
        language='en',
        content=content,
        content_hash=_digest(content),
        created_at=created_at,
    ))


def _analysis_job(db, run):
    policy = _persist(db, AIRoutingPolicy(
        organization_id=run.organization_id,
        name=f'refresh-policy-{uuid4()}',
        mode='manual_single',
    ))
    return _persist(db, AIJob(
        organization_id=run.organization_id,
        created_by_user_id=run.owner_user_id,
        knowledge_object_id=run.knowledge_object_id,
        job_key=f'refresh-analysis-{uuid4()}',
        policy_id=policy.id,
        goal='Extract supported claims',
        output_contract='ktp_v1',
        stage='claim_extraction',
        status='completed_with_failures',
    ))


def _analysis_item(job, position, status, *, source=None, document=None, fingerprint=None):
    return AIJobItem(
        organization_id=job.organization_id,
        job_id=job.id,
        item_key=f'item-{position}',
        position=position,
        prompt='Extract supported claims',
        status=status,
        source_id=source.id if source is not None else None,
        document_id=document.id if document is not None else None,
        input_fingerprint=fingerprint,
    )


def _fingerprint(source, document, conversion=None):
    return tracking.source_document_fingerprint(
        source_id=source.id,
        source_title=source.title,
        document_id=document.id,
        document_title=document.title,
        language=document.language,
        content_hash=document.content_hash,
        content=document.content,
        conversion_id=conversion.id if conversion is not None else None,
        conversion_output_hash=conversion.output_hash if conversion is not None else None,
        prompt_version=tracking.EXTRACTION_PROMPT_VERSION,
    )


def _sync_job(db, run, payload, *, owned=True):
    return _persist(db, SyncJob(
        organization_id=run.organization_id,
        owner_user_id=run.owner_user_id if owned else None,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        payload=payload,
    ))


def _result(db, run, position, *, job=None, source=None, status='not_imported',
            comparison='new', selected=False):
    url = f'https://example.invalid/results/{position}'
    return _persist(db, KnowledgeWebSearchResult(
        organization_id=run.organization_id,
        run_id=run.id,
        position=position,
        url=url,
        normalized_url=url,
        url_hash=_digest(url),
        ingestion_job_id=job.id if job is not None else None,
        source_id=source.id if source is not None else None,
        import_status=status,
        comparison_state=comparison,
        selected=selected,
    ))


def test_baselines_returns_empty_without_requested_or_completed_sources(db_session, refresh_run):
    source = _source(db_session, refresh_run, 'Unanalyzed source')
    _document(db_session, source, 'Saved page', 'Unanalyzed text', datetime.now(timezone.utc))

    assert refresh.baselines(db_session, refresh_run, []) == {}
    assert refresh.baselines(db_session, refresh_run, [source.id]) == {}


def test_baselines_uses_latest_completed_extraction_and_rechecks_fingerprint(db_session, refresh_run):
    source = _source(db_session, refresh_run, 'Saved page')
    archived_source = _source(db_session, refresh_run, 'Archived page')
    now = datetime.now(timezone.utc)
    archived_source.archived_at = now
    older = _document(db_session, source, 'Old successful extraction', 'Old text', now - timedelta(days=2))
    chosen = _document(db_session, source, 'Latest successful extraction', 'Cafe\u0301  \r\nNext line.\r\n', now - timedelta(days=1))
    failed = _document(db_session, source, 'Failed newer extraction', 'Partial text', now)
    archived = _document(db_session, archived_source, 'Archived extraction', 'Archived text', now)
    provenance = {
        'etag': '"saved-v2"',
        'last_modified': 'Wed, 01 Jan 2025 00:00:00 GMT',
        'retrieved_at': '2025-01-02T03:04:05+00:00',
        'validation_count': 3,
    }
    conversion = _persist(db_session, DocumentConversion(
        organization_id=refresh_run.organization_id,
        document_id=chosen.id,
        original_filename='saved.html',
        source_hash=_digest('<p>Saved page</p>'),
        source_size_bytes=len(b'<p>Saved page</p>'),
        output_hash=chosen.content_hash,
        converter_name='html',
        converter_version='2.1',
        conversion_options={'include_tables': True},
        warnings={'url_provenance': provenance},
        is_current=True,
    ))
    job = _analysis_job(db_session, refresh_run)
    db_session.add_all([
        _analysis_item(job, 0, 'completed', source=source, document=older,
                       fingerprint=_fingerprint(source, older)),
        _analysis_item(job, 1, 'completed', source=source, document=chosen,
                       fingerprint=_fingerprint(source, chosen, conversion)),
        _analysis_item(job, 2, 'failed', source=source, document=failed,
                       fingerprint=_fingerprint(source, failed)),
        _analysis_item(job, 3, 'completed', source=archived_source, document=archived,
                       fingerprint=_fingerprint(archived_source, archived)),
    ])
    db_session.flush()
    ids = [source.id, archived_source.id]
    expected = {
        'document_id': str(chosen.id),
        'language': 'en',
        'text': chosen.content_hash,
        'raw': conversion.source_hash,
        'normalized_text_hash': _digest('Caf\u00e9\nNext line.'),
        'conversion_id': str(conversion.id),
        **provenance,
        'parser': {'name': 'html', 'version': '2.1', 'options': {'include_tables': True}},
    }
    assert refresh.baselines(db_session, refresh_run, ids) == {source.id: expected}

    conversion.output_hash = _digest('Updated converter output')
    db_session.flush()

    assert refresh.baselines(db_session, refresh_run, ids) == {
        source.id: {**expected, 'text': None, 'raw': None},
    }


def test_baselines_reports_defaults_for_completed_document_without_conversion(db_session, refresh_run):
    source = _source(db_session, refresh_run, 'Plain text source')
    document = _document(db_session, source, 'Plain text', 'Plain text.', datetime.now(timezone.utc))
    job = _analysis_job(db_session, refresh_run)
    db_session.add(_analysis_item(
        job, 0, 'completed', source=source, document=document,
        fingerprint=_fingerprint(source, document),
    ))
    db_session.flush()

    assert refresh.baselines(db_session, refresh_run, [source.id]) == {source.id: {
        'document_id': str(document.id),
        'language': 'en',
        'text': _digest('Plain text.'),
        'raw': None,
        'normalized_text_hash': _digest('Plain text.'),
        'conversion_id': None,
        'etag': None,
        'last_modified': None,
        'retrieved_at': None,
        'validation_count': 0,
        'parser': {'name': None, 'version': None, 'options': {}},
    }}


def test_outcomes_returns_empty_when_no_results_reference_ingestion(db_session, refresh_run):
    pending = _result(db_session, refresh_run, 0)

    assert refresh.outcomes(db_session, refresh_run, []) == {}
    assert refresh.outcomes(db_session, refresh_run, [pending]) == {}


def test_outcomes_reads_exact_document_and_check_from_owner_jobs(db_session, refresh_run):
    source = _source(db_session, refresh_run, 'Imported page')
    now = datetime.now(timezone.utc)
    imported = _document(db_session, source, 'Imported version', 'Initial content', now - timedelta(days=1))
    _document(db_session, source, 'Newer version', 'Updated unrelated content', now)
    check = {'state': 'unchanged', 'validation_count': 4}
    requested_job = _sync_job(db_session, refresh_run, {
        'result': {'document_id': str(imported.id)},
        'refresh_check': check,
    })
    malformed_job = _sync_job(db_session, refresh_run, {
        'result': {'document_id': 'invalid-uuid'},
        'refresh_check': {'state': 'blocked'},
    })
    empty_job = _sync_job(db_session, refresh_run, {})
    unowned_job = _sync_job(db_session, refresh_run, {'refresh_check': check}, owned=False)
    _sync_job(db_session, refresh_run, {'refresh_check': check})
    items = [
        _result(db_session, refresh_run, 0, job=requested_job, source=source),
        _result(db_session, refresh_run, 1, job=requested_job, source=source),
        _result(db_session, refresh_run, 2, job=malformed_job),
        _result(db_session, refresh_run, 3, job=empty_job),
        _result(db_session, refresh_run, 4, job=unowned_job),
        _result(db_session, refresh_run, 5),
    ]

    assert refresh.outcomes(db_session, refresh_run, items) == {
        requested_job.id: (imported.id, 'unchanged', check),
        malformed_job.id: (None, 'blocked', {'state': 'blocked'}),
        empty_job.id: (None, None, None),
    }


def test_summary_counts_discovery_refresh_and_analysis_independently(db_session, refresh_run):
    used_source = _source(db_session, refresh_run, 'Used result')
    result_only_source = _source(db_session, refresh_run, 'Result without analysis')
    analysis_only_source = _source(db_session, refresh_run, 'Analysis outside result set')
    cases = [
        ('succeeded', 'text_changed', 'changed', True, used_source, True),
        ('succeeded', 'unchanged', 'previously_seen', True, used_source, True),
        ('succeeded', 'raw_changed', 'already_saved', False, result_only_source, True),
        ('rejected', 'inaccessible', 'already_saved', True, None, True),
        ('queued', None, 'new', True, None, True),
        ('succeeded', 'unchanged', 'new', True, None, False),
    ]
    for position, (status, state, comparison, selected, source, owned) in enumerate(cases):
        job = None
        if state is not None:
            job = _sync_job(db_session, refresh_run, {'refresh_check': {'state': state}}, owned=owned)
        _result(db_session, refresh_run, position, job=job, source=source,
                status=status, comparison=comparison, selected=selected)
    other_run = _persist(db_session, KnowledgeWebSearchRun(
        organization_id=refresh_run.organization_id,
        owner_user_id=refresh_run.owner_user_id,
        knowledge_object_id=refresh_run.knowledge_object_id,
        mode='manual_update',
    ))
    _result(db_session, other_run, 0, source=analysis_only_source, selected=True)
    expected = dict(
        discovered=6, unique=6, selected=5, retrieved=4, unchanged=1, changed=1, new=2,
        fully_analyzed=0, partially_analyzed=0, inaccessible=1, failed=1, used=0, pending=1, review=2,
    )
    assert refresh.summary(db_session, refresh_run) == expected

    job = _analysis_job(db_session, refresh_run)
    db_session.add_all([
        _analysis_item(job, 0, 'completed', source=used_source),
        _analysis_item(job, 1, 'failed', source=used_source),
        _analysis_item(job, 2, 'pending', source=analysis_only_source),
        _analysis_item(job, 3, 'completed'),
    ])
    refresh_run.knowledge_update_job_id = job.id
    refresh_run.discovery_metadata = {'queries': [
        {'results_retrieved': 5}, {'results_retrieved': 4}, {'results_retrieved': None}, {},
    ]}
    db_session.flush()

    assert refresh.summary(db_session, refresh_run) == {
        **expected, 'discovered': 9, 'used': 1, 'fully_analyzed': 1, 'partially_analyzed': 2,
    }
