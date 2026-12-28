"""Database contracts for source selection, update history, and finalization."""

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy, AIWorkingMemory
from app.models.ai_execution import AIExecution
from app.models.document import Document
from app.models.enums import AIOperationType, AIParentType, SyncJobStatus, SyncJobType
from app.models.knowledge_component_audit import KnowledgeComponentAudit
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.knowledge_version import KnowledgeVersion
from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.models.user import User
from app.services import knowledge_update_service as updates
from app.services import source_refresh
from app.services.knowledge_update_tracking import (
    EXTRACTION_PROMPT_VERSION,
    source_document_fingerprint,
)


def _persist(db, row):
    db.add(row)
    db.flush()
    return row


def _create(client, db, headers, model, route, **payload):
    response = client.post(route, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return db.get(model, UUID(response.json()['id']))


def _topic(client, db, headers):
    return _create(client, db, headers, KnowledgeObject, '/api/v1/knowledge',
                   canonical_name=f'Source update {uuid4()}', object_type='topic')


def _source(client, db, headers, title):
    return _create(client, db, headers, Source, '/api/v1/sources',
                   title=title, source_type='scientific_paper')


def _document(client, db, headers, source, title):
    return _create(client, db, headers, Document, f'/api/v1/documents?source_id={source.id}',
                   title=title, content=f'{title}: the measured result is 14 mg/L.')


@pytest.fixture
def update_context(client, db_session, register_org):
    account = register_org()
    headers = account['headers']
    user = db_session.get(User, UUID(account['user']['id']))
    topic = _topic(client, db_session, headers)
    scope = dict(organization_id=user.organization_id, user_id=user.id,
                 knowledge_object_id=topic.id)
    return headers, topic, scope


def _job(db, scope, **overrides):
    policy = _persist(db, AIRoutingPolicy(
        organization_id=scope['organization_id'], name=f'updates-{uuid4()}', mode='manual_single',
    ))
    fields = dict(organization_id=scope['organization_id'],
                  knowledge_object_id=scope['knowledge_object_id'],
                  created_by_user_id=scope['user_id'], policy_id=policy.id,
                  job_key=f'update-{uuid4()}', goal='Extract supported claims',
                  output_contract='ktp_v1', stage='claim_extraction', status='completed')
    fields.update(overrides)
    return _persist(db, AIJob(**fields))


def _item(db, job, position, document=None, *, status='completed', fingerprint=None, reason=None):
    return _persist(db, AIJobItem(
        organization_id=job.organization_id, job_id=job.id, position=position,
        item_key=f'item-{position}', prompt='Extract supported claims',
        source_id=document.source_id if document is not None else None,
        document_id=document.id if document is not None else None,
        status=status, input_fingerprint=fingerprint, failure_reason=reason,
    ))


def _run(db, scope, provider='brave', job=None):
    return _persist(db, KnowledgeWebSearchRun(
        organization_id=scope['organization_id'], owner_user_id=scope['user_id'],
        knowledge_object_id=scope['knowledge_object_id'], provider=provider,
        mode='manual_update', status='completed',
        knowledge_update_job_id=job.id if job is not None else None,
        knowledge_update_status='processing' if job is not None else 'not_started',
    ))


def _result(db, run, source, position, *, selected=True, status='succeeded', ingestion=None):
    url = f'https://example.invalid/{position}'
    return _persist(db, KnowledgeWebSearchResult(
        organization_id=run.organization_id, run_id=run.id, source_id=source.id,
        url=url, normalized_url=url, url_hash=sha256(url.encode()).hexdigest(),
        position=position, selected=selected, import_status=status,
        ingestion_job_id=ingestion.id if ingestion is not None else None,
    ))


@pytest.mark.parametrize('service', [updates.list_update_sources, updates.list_updates])
def test_list_rejects_topic_in_another_tenant(db_session, register_org, update_context, service):
    _, topic, _ = update_context
    other = register_org()
    user = db_session.get(User, UUID(other['user']['id']))
    with pytest.raises(HTTPException) as error:
        service(db_session, organization_id=user.organization_id, user_id=user.id,
                knowledge_object_id=topic.id, limit=1, offset=0)
    assert (error.value.status_code, error.value.detail) == (404, 'Knowledge object not found')


def test_source_list_filters_search_results_and_handles_run_scope(db_session, client, update_context):
    headers, _, scope = update_context
    selected = _source(client, db_session, headers, 'Selected')
    unselected = _source(client, db_session, headers, 'Unselected')
    failed = _source(client, db_session, headers, 'Failed import')
    eligible = _document(client, db_session, headers, selected, 'Eligible text')
    blank = _document(client, db_session, headers, selected, 'Blank text')
    blank.content = '   '
    _document(client, db_session, headers, unselected, 'Unselected text')
    _document(client, db_session, headers, failed, 'Failed import text')
    run = _run(db_session, scope)
    _result(db_session, run, selected, 0)
    _result(db_session, run, unselected, 1, selected=False)
    _result(db_session, run, failed, 2, status='failed')

    page = updates.list_update_sources(db_session, **scope, search_run_id=run.id, limit=1, offset=0)
    assert page == {'items': [{
        'document_id': eligible.id, 'document_title': eligible.title,
        'source_id': selected.id, 'source_title': selected.title,
        'extraction_status': getattr(eligible.extraction_status, 'value', eligible.extraction_status),
        'updated_at': eligible.updated_at,
    }], 'total': 1, 'limit': 1, 'offset': 0}
    assert updates.list_update_sources(
        db_session, **scope, search_run_id=run.id, limit=1, offset=1,
    ) == {'items': [], 'total': 1, 'limit': 1, 'offset': 1}

    other_topic = _topic(client, db_session, headers)
    other_run = _run(db_session, {**scope, 'knowledge_object_id': other_topic.id})
    _result(db_session, other_run, selected, 0)
    assert updates.list_update_sources(
        db_session, **scope, search_run_id=other_run.id, limit=2, offset=3,
    ) == {'items': [], 'total': 0, 'limit': 2, 'offset': 3}
    with pytest.raises(HTTPException) as error:
        updates.list_update_sources(db_session, **scope, search_run_id=uuid4(), limit=1, offset=0)
    assert (error.value.status_code, error.value.detail) == (404, 'Search session not found')


def test_saved_url_selection_requires_exact_ingestion_document_and_ready_state(
    db_session, client, update_context,
):
    headers, _, scope = update_context
    source = _source(client, db_session, headers, 'Saved URL')
    stale = _document(client, db_session, headers, source, 'Older document')
    fresh = _document(client, db_session, headers, source, 'Refreshed document')
    run = _run(db_session, scope, provider=source_refresh.PROVIDER)
    result = _result(db_session, run, source, 0)

    def list_documents():
        return updates.list_update_sources(db_session, **scope, search_run_id=run.id, limit=5, offset=0)

    assert list_documents() == {'items': [], 'total': 0, 'limit': 5, 'offset': 0}
    ingestion = _persist(db_session, SyncJob(
        organization_id=scope['organization_id'], owner_user_id=scope['user_id'],
        job_type=SyncJobType.DOCUMENT_INGESTION, status=SyncJobStatus.SUCCEEDED,
        payload={'result': {'document_id': str(fresh.id)}, 'refresh_check': {'state': 'unchanged'}},
    ))
    result.ingestion_job_id = ingestion.id
    db_session.flush()
    assert list_documents()['items'] == []

    ingestion.payload = {'result': {'document_id': str(fresh.id)},
                         'refresh_check': {'state': 'text_changed'}}
    db_session.flush()
    page = list_documents()
    assert page['total'] == 1
    assert [item['document_id'] for item in page['items']] == [fresh.id]
    assert stale.id != fresh.id


def test_source_list_excludes_only_current_completed_fingerprint(db_session, client, update_context):
    headers, _, scope = update_context
    source = _source(client, db_session, headers, 'Fingerprint source')
    processed = _document(client, db_session, headers, source, 'Processed')
    pending = _document(client, db_session, headers, source, 'Pending')
    job = _job(db_session, scope)
    for position, document, status in [(0, processed, 'completed'), (1, pending, 'failed')]:
        document.content_hash = None
        fingerprint = source_document_fingerprint(
            source_id=source.id, source_title=source.title, document_id=document.id,
            document_title=document.title, language=document.language, content_hash=None,
            content=document.content, conversion_id=None, conversion_output_hash=None,
            prompt_version=EXTRACTION_PROMPT_VERSION,
        )
        _item(db_session, job, position, document, status=status, fingerprint=fingerprint)

    page = updates.list_update_sources(db_session, **scope, limit=5, offset=0)
    assert page['total'] == 1
    assert [item['document_id'] for item in page['items']] == [pending.id]
    processed.content += ' A later observation changed the text.'
    db_session.flush()
    page = updates.list_update_sources(db_session, **scope, limit=5, offset=0)
    assert page['total'] == 2
    assert {item['document_id'] for item in page['items']} == {processed.id, pending.id}


def _event(db, job, item, kind, **content):
    payload = {'event_kind': kind, **content}
    return _persist(db, AIWorkingMemory(
        organization_id=job.organization_id, job_key=job.job_key, kind='processing_checkpoint',
        status='active', source_id=item.source_id, document_id=item.document_id, item_key=item.item_key,
        content=payload, content_hash=sha256(repr(payload).encode()).hexdigest(), created_by='system',
    ))


def _execution(db, job):
    now = datetime.now(timezone.utc)
    return _persist(db, AIExecution(
        organization_id=job.organization_id, user_id=job.created_by_user_id,
        parent_type=AIParentType.AI_JOB.value, ai_job_id=job.id,
        knowledge_object_id=job.knowledge_object_id, stage='claim_extraction',
        operation_type=AIOperationType.COMPLETION.value, provider='fixture-provider',
        model='fixture-model', started_at=now, completed_at=now, status='succeeded',
        input_tokens=7, output_tokens=5, total_tokens=None,
    ))


def test_history_reports_failures_and_only_attributable_source_usage(db_session, client, update_context):
    headers, _, scope = update_context
    _job(db_session, scope, output_contract=None)
    assert updates.list_updates(db_session, **scope, limit=2, offset=0) == {
        'items': [], 'total': 0, 'limit': 2, 'offset': 0,
    }
    job = _job(db_session, scope, status='completed_with_failures')
    source = _source(client, db_session, headers, 'History source')
    document = _document(client, db_session, headers, source, 'History document')
    complete = _item(db_session, job, 0, document)
    failed = _item(db_session, job, 1, document, status='failed', reason='Invalid package')
    orphan = _item(db_session, job, 2, status='failed', reason='No document assigned')
    _event(db_session, job, complete, 'ai_execution', provider='fixture-provider',
           model='fixture-model', total_tokens=12)
    _event(db_session, job, complete, 'ai_execution', provider='fixture-provider',
           model='fixture-model', total_tokens=None)
    _event(db_session, job, complete, 'ai_execution', provider='fixture-provider', total_tokens=100)
    _event(db_session, job, orphan, 'ai_execution', provider='fixture-provider',
           model='fixture-model', total_tokens=200)
    _event(db_session, job, complete, 'next_action', action='Review failures')
    _execution(db_session, job)

    assert updates.list_updates(db_session, **scope, limit=1, offset=1) == {
        'items': [], 'total': 1, 'limit': 1, 'offset': 1,
    }
    page = updates.list_updates(db_session, **scope, limit=1, offset=0)
    assert page['total'] == 1
    view, = page['items']
    assert view['job_id'] == job.id
    assert view['progress'] == {'total': 3, 'completed': 1, 'failed': 2}
    assert view['failures'] == [
        {'item_key': failed.item_key, 'reason': 'Invalid package', 'source_id': source.id,
         'source_title': source.title, 'document_id': document.id, 'document_title': document.title},
        {'item_key': orphan.item_key, 'reason': 'No document assigned', 'source_id': None,
         'source_title': None, 'document_id': None, 'document_title': None},
    ]
    assert view['source_documents'] == [{
        'source_id': source.id, 'source_title': source.title,
        'document_id': document.id, 'document_title': document.title,
        'ai_usage': [{'provider': 'fixture-provider', 'model': 'fixture-model',
                      'calls': 2, 'total_tokens': 12}],
    }]
    assert len(view['events']) == 5
    assert [event['action'] for event in view['events'] if event['kind'] == 'next_action'] == [
        'Review failures',
    ]
    assert view['ai_usage'] == [{
        'provider': 'fixture-provider', 'model': 'fixture-model', 'calls': 1,
        'input_tokens': 7, 'output_tokens': 5, 'total_tokens': 12, 'share_percent': 100.0,
    }]
    assert (view['execution_count'], view['total_tokens'], view['knowledge_version']) == (1, 12, None)


@pytest.mark.parametrize('override', [{'output_contract': None}, {'knowledge_object_id': None}, {'status': 'running'}])
def test_finalize_ignores_ineligible_jobs(db_session, update_context, override):
    _, topic, scope = update_context
    job = _job(db_session, scope, **override)
    run = _run(db_session, scope, job=job)
    initial_version = topic.version
    assert updates.finalize_source_update(db_session, job=job) is None
    db_session.refresh(topic)
    db_session.refresh(run)
    assert topic.version == initial_version
    assert (run.knowledge_update_status, run.knowledge_version_id) == ('processing', None)


def _package(db, job, outcomes):
    return _persist(db, KnowledgeTransferRecord(
        organization_id=job.organization_id, knowledge_object_id=job.knowledge_object_id,
        submitted_by=f'user:{job.created_by_user_id}', job_key=job.job_key, item_key='item-0',
        package_hash=sha256(job.job_key.encode()).hexdigest(), raw='{"claims":[]}', ktp_version=1,
        status='reconciled', validation={'claims': [{'accepted': True}, {'accepted': False}]},
        reconciliation={'claims': outcomes},
    ))


def test_finalize_no_change_completes_linked_run_without_version(db_session, update_context):
    _, topic, scope = update_context
    job = _job(db_session, scope, status='completed_with_failures')
    run = _run(db_session, scope, job=job)
    _package(db_session, job, [{'outcome': 'equivalent', 'evidence_created': 0, 'links_created': 0}])
    initial_version = topic.version
    assert updates.finalize_source_update(db_session, job=job) is None
    db_session.refresh(run)
    db_session.refresh(topic)
    assert (run.knowledge_update_status, run.knowledge_version_id) == ('completed_no_change', None)
    assert topic.version == initial_version
    view, = updates.list_updates(db_session, **scope, limit=1, offset=0)['items']
    assert view['knowledge_version'] is None
    assert view['progress'] == {'total': 0, 'completed': 0, 'failed': 0}


def _audit(db, job, package, paragraph):
    text = f'Measurement paragraph {paragraph}.'
    return _persist(db, KnowledgeComponentAudit(
        organization_id=job.organization_id, knowledge_object_id=job.knowledge_object_id,
        package_id=package.id, item_key='item-0', attempt=1, component_key=f'paragraph:{paragraph}',
        component_kind='paragraph', component_text=text,
        component_hash=sha256(text.encode()).hexdigest(), disposition='represented',
        reason='The claim cites this measurement.', prompt_version='component-audit-v1',
    ))


def test_finalize_versions_completed_documents_and_backfills_audit_on_replay(
    db_session, client, update_context,
):
    headers, topic, scope = update_context
    source = _source(client, db_session, headers, 'Versioned source')
    complete = _document(client, db_session, headers, source, 'Fully extracted')
    mixed = _document(client, db_session, headers, source, 'Partial extraction')
    inconsistent = _document(client, db_session, headers, source, 'Different fingerprints')
    job = _job(db_session, scope, status='completed_with_failures')
    run = _run(db_session, scope, job=job)
    _item(db_session, job, 0, complete, fingerprint='a' * 64)
    _item(db_session, job, 1, mixed, fingerprint='b' * 64)
    _item(db_session, job, 2, mixed, status='failed', fingerprint='b' * 64)
    _item(db_session, job, 3, inconsistent, fingerprint='c' * 64)
    _item(db_session, job, 4, inconsistent, fingerprint='d' * 64)
    new_claim, equivalent_claim = str(uuid4()), str(uuid4())
    package = _package(db_session, job, [
        {'claim_id': new_claim, 'outcome': 'new_claim', 'evidence_created': 2, 'links_created': 1},
        {'claim_id': equivalent_claim, 'outcome': 'equivalent', 'evidence_created': 1, 'links_created': 2},
        {'outcome': 'unsupported', 'evidence_created': 0, 'links_created': 0},
    ])
    audit = _audit(db_session, job, package, 1)
    _execution(db_session, job)
    initial_version = topic.version

    version = updates.finalize_source_update(db_session, job=job)
    assert version is not None
    db_session.refresh(version)
    db_session.refresh(topic)
    db_session.refresh(run)
    db_session.refresh(audit)
    assert version.version == topic.version == initial_version + 1
    expected_audit = {
        'job_id': str(job.id), 'job_key': job.job_key, 'source_ids': [str(source.id)],
        'document_ids': sorted([str(complete.id), str(inconsistent.id)]),
        'source_fingerprints': {str(complete.id): 'a' * 64}, 'package_ids': [str(package.id)],
        'claim_ids': sorted([new_claim, equivalent_claim]), 'accepted_claims': 1, 'new_claims': 1,
        'evidence_created': 3, 'evidence_links_created': 3, 'models': ['fixture-provider/fixture-model'],
    }
    source_update = version.snapshot['source_update']
    assert {key: source_update[key] for key in expected_audit} == expected_audit
    assert source_update['previous_version'] == initial_version
    assert source_update['new_version'] == version.version
    assert source_update['processing_status'] == job.status
    assert source_update['added_source_ids'] == [str(source.id)]
    assert source_update['evidence_changes'] == {
        'claims_accepted': 1, 'claims_new_or_variant': 1,
        'changed_claim_ids': sorted([new_claim, equivalent_claim]),
        'evidence_created': 3, 'evidence_links_created': 3,
    }

    assert audit.knowledge_version_id == version.id
    assert (run.knowledge_update_status, run.knowledge_version_id) == ('completed_version', version.id)
    view, = updates.list_updates(db_session, **scope, limit=1, offset=0)['items']
    assert view['knowledge_version'] == version.version
    assert (view['accepted_claims'], view['new_claims'], view['evidence_created'],
            view['evidence_links_created']) == (1, 1, 3, 3)
    assert [row['id'] for row in view['packages']] == [package.id]

    late_audit = _audit(db_session, job, package, 2)
    assert late_audit.knowledge_version_id is None
    original_snapshot = version.snapshot['source_update'].copy()
    assert updates.finalize_source_update(db_session, job=job) is None
    db_session.refresh(late_audit)
    db_session.refresh(topic)
    db_session.refresh(version)
    db_session.refresh(run)
    assert late_audit.knowledge_version_id == version.id
    assert topic.version == initial_version + 1
    assert version.snapshot['source_update'] == original_snapshot
    assert (run.knowledge_update_status, run.knowledge_version_id) == ('completed_version', version.id)
    assert db_session.scalars(select(KnowledgeVersion.id).where(
        KnowledgeVersion.organization_id == job.organization_id,
        KnowledgeVersion.knowledge_object_id == topic.id,
        KnowledgeVersion.snapshot['source_update']['job_id'].as_string() == str(job.id),
    )).all() == [version.id]
