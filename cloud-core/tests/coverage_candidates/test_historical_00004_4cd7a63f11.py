"""Database regression tests for the workspace command worker (ADR-125)."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.evidence import Evidence
from app.models.knowledge_schema import Category, SectionDefinition
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.models.synthesis import SynthesisRun
from app.services import knowledge_query_service, synthesis_service, workspace_service
from app.workers.tasks import ingest_document_job


@pytest.fixture
def make_command(db_session, register_org):
    owner = register_org()
    organization_id = UUID(owner['organization']['id'])
    user_id = UUID(owner['user']['id'])

    def make(intent, scope=None, *, budget=None, model_config=None, archived=False):
        command = workspace_service.create(
            db_session, organization_id=organization_id, user_id=user_id,
            text='Review the available evidence.',
        )
        version = workspace_service.get_version(db_session, command)
        now = datetime.now(timezone.utc)
        version.intent = intent
        version.scope = scope or {}
        version.budget = budget or {}
        version.model_config_ = model_config or {}
        version.executed_at = now
        version.execution_state = command.state = 'queued'
        command.last_executed_version = version.version
        if archived:
            command.archived_at = now
        db_session.commit()
        return command, version

    return make


@pytest.fixture
def retained_document(db_session, make_command):
    command, _ = make_command('unknown', archived=True)
    source = Source(
        organization_id=command.organization_id, owner_user_id=command.user_id,
        source_type='user_upload', title='Workspace test source',
    )
    db_session.add(source)
    db_session.flush()
    document = Document(
        organization_id=command.organization_id, source_id=source.id, title='Retained document',
    )
    db_session.add(document)
    db_session.flush()
    conversion = DocumentConversion(
        organization_id=command.organization_id, document_id=document.id,
        original_filename='example.pdf', source_hash='a' * 64, source_mime_type='application/pdf',
        source_size_bytes=100, storage_path='fixtures/example.pdf',
        converter_name='fixture', converter_version='1', is_current=True,
    )
    db_session.add(conversion)
    db_session.commit()
    return document, conversion


def assert_execute_state(db, command, version, state):
    outcome = workspace_service.execute(db, command_id=command.id, version=version.version)
    assert outcome == {'command_id': str(command.id), 'version': version.version, 'state': state}
    db.refresh(command)
    db.refresh(version)
    assert command.state == version.execution_state == state
    assert command.error == version.error
    assert (version.finished_at is not None) == (state != 'running')
    return version.result


def test_execute_skips_missing_command(db_session):
    assert workspace_service.execute(db_session, command_id=uuid4(), version=1) == {'skipped': True}


def test_claims_from_page_records_location_counts_and_skips_terminal_retry(
    db_session, make_command, retained_document,
):
    document, _ = retained_document
    for page in (37, 38, None):
        db_session.add(Evidence(
            organization_id=document.organization_id, source_id=document.source_id,
            document_id=document.id, page_number=page, summary=f'Evidence location {page}',
        ))
    db_session.commit()
    command, version = make_command('claims_from_page', {'document_id': str(document.id), 'page': '37'})
    result = assert_execute_state(db_session, command, version, 'completed')
    assert result['document_id'] == str(document.id)
    assert result['page'] == 37
    assert result['evidence_on_page'] == 1
    assert result['evidence_in_document_without_a_location'] == 1
    assert result['claims'] == []
    finished_at = version.finished_at
    assert workspace_service.execute(db_session, command_id=command.id, version=version.version) == {
        'skipped': True, 'state': 'completed',
    }
    db_session.refresh(version)
    assert version.finished_at == finished_at
    assert version.result == result


def test_unsupported_statements_with_no_publication(db_session, make_command):
    command, version = make_command('unsupported_statements', {'knowledge_object_id': str(uuid4())})
    result = assert_execute_state(db_session, command, version, 'completed')
    assert result['publication_id'] is None
    assert result['sentences'] == []
    assert 'no publication' in result['note']


def test_explicit_missing_publication_records_http_error(db_session, make_command):
    command, version = make_command('unsupported_statements', {
        'knowledge_object_id': str(uuid4()), 'publication_id': str(uuid4()),
    })
    assert assert_execute_state(db_session, command, version, 'failed') is None
    assert version.error == 'Publication not found.'


def test_section_applicability_records_the_requested_definition(db_session, make_command):
    command, version = make_command('section_applicability', {})
    # Set up the requested scope on a fresh version before marking it executed.
    category = Category(organization_id=command.organization_id, name='Plants', slug='workspace-plants')
    db_session.add(category)
    db_session.flush()
    db_session.add(SectionDefinition(
        organization_id=command.organization_id, category_id=category.id,
        key='composition', title='Composition',
    ))
    db_session.commit()
    command, version = make_command('section_applicability', {
        'category_id': str(category.id), 'section_key': 'composition',
    })
    result = assert_execute_state(db_session, command, version, 'completed')
    assert result['section_key'] == 'composition'
    assert result['title'] == 'Composition'
    assert result['origin'] == 'category_schema'
    assert result['topics'] == []


@pytest.mark.parametrize('dispatch_succeeds', [False, True], ids=['broker-down', 'worker-succeeded'])
def test_reprocess_persists_job_before_dispatch(db_session, make_command, retained_document, monkeypatch,
                                                dispatch_succeeds):
    document, original = retained_document
    command, version = make_command('reprocess_document', {'document_id': str(document.id)})
    dispatched = []

    def dispatch(job_id):
        dispatched.append(job_id)
        db_session.refresh(version)
        assert version.sync_job_id == UUID(job_id)
        job = db_session.get(SyncJob, UUID(job_id))
        assert job.status == SyncJobStatus.QUEUED
        if not dispatch_succeeds:
            raise ConnectionError('test broker unavailable')
        job.status = SyncJobStatus.SUCCEEDED
        db_session.commit()

    monkeypatch.setattr(ingest_document_job, 'delay', dispatch)
    expected_state = 'completed' if dispatch_succeeds else 'running'
    result = assert_execute_state(db_session, command, version, expected_state)
    job = db_session.get(SyncJob, version.sync_job_id)
    conversion = db_session.get(DocumentConversion, UUID(result['conversion_id']))
    expected_status = 'succeeded' if dispatch_succeeds else 'queued'
    assert dispatched == [str(job.id)]
    assert result == {'conversion_id': str(conversion.id), 'job_id': str(job.id), 'job_status': expected_status}
    assert job.status.value == expected_status
    assert job.job_type == SyncJobType.DOCUMENT_INGESTION
    assert job.owner_user_id == command.user_id
    assert job.organization_id == command.organization_id
    assert job.document_id == document.id
    assert job.payload['source_id'] == str(document.source_id)
    assert job.payload['conversion_id'] == str(conversion.id)
    assert job.payload['source_hash'] == original.source_hash
    assert conversion.id != original.id
    assert conversion.document_id == document.id
    assert conversion.trigger == 'workspace'
    assert conversion.storage_path == original.storage_path
    db_session.refresh(original)
    assert original.is_current and not conversion.is_current


def test_continue_previous_reports_no_eligible_command(db_session, make_command):
    make_command('unsupported_statements', archived=True)
    command, version = make_command('continue_previous')
    result = assert_execute_state(db_session, command, version, 'completed')
    assert result == {'resumed': None, 'note': 'You have no unfinished command to continue.'}


def test_continue_previous_resumes_latest_unarchived_command(db_session, make_command):
    scope = {'knowledge_object_id': str(uuid4())}
    older, older_version = make_command('unsupported_statements', scope)
    latest, latest_version = make_command('unsupported_statements', scope)
    archived, archived_version = make_command('unsupported_statements', scope, archived=True)
    now = datetime.now(timezone.utc)
    older.last_activity_at = now - timedelta(minutes=2)
    latest.last_activity_at = now - timedelta(minutes=1)
    archived.last_activity_at = now
    db_session.commit()
    command, version = make_command('continue_previous')
    result = assert_execute_state(db_session, command, version, 'completed')
    assert result == {'resumed': str(latest.id), 'outcome': {
        'command_id': str(latest.id), 'version': latest_version.version, 'state': 'completed',
    }}
    for previous_version in (latest_version, older_version, archived_version):
        db_session.refresh(previous_version)
    assert latest_version.execution_state == 'completed'
    assert latest_version.result['sentences'] == []
    assert older_version.execution_state == archived_version.execution_state == 'queued'


@pytest.mark.parametrize('starting_status', ['blocked', 'queued'])
def test_execute_and_resume_synthesis_across_a_provider_stop(db_session, make_command, monkeypatch,
                                                             starting_status):
    topic_id = uuid4()
    command, version = make_command('synthesis', {
        'knowledge_object_id': str(topic_id), 'section_key': 'composition',
        'directness': 'direct', 'terms': ['safety'], 'population': 'human',
    }, budget={'context_tokens': 8000, 'max_output_tokens': 400, 'max_calls': 2, 'allow_partial': True})
    policy = AIRoutingPolicy(organization_id=command.organization_id, name='Test checkpoint', mode='manual_single')
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=command.organization_id, job_key='workspace-checkpoint', goal=version.text,
        policy_id=policy.id, status=starting_status,
    )
    db_session.add(job)
    db_session.commit()
    stop_reason = 'Provider temporarily unavailable'
    advances = []

    def create_run(db, *, organization_id, user_id, knowledge_object_id, task, budgets, policy_id,
                   section_key, directness, terms, allow_partial):
        assert (organization_id, user_id) == (command.organization_id, command.user_id)
        assert (knowledge_object_id, task, policy_id) == (topic_id, version.text, None)
        assert (section_key, directness, terms) == ('composition', 'direct', ['safety', 'human'])
        assert (budgets.context_tokens, budgets.max_output_tokens, budgets.max_calls) == (8000, 400, 2)
        assert allow_partial is True
        run = SynthesisRun(
            organization_id=organization_id, created_by_user_id=user_id, task=task,
            section_key=section_key, budgets=vars(budgets), allow_partial=allow_partial,
            prompt_version='test-checkpoint', policy_id=policy.id, status=starting_status,
            failure_reason=stop_reason if starting_status == 'blocked' else None,
            ai_job_keys=[job.job_key], input_units=1, pending_units=1,
        )
        db.add(run)
        db.commit()
        return run

    def advance(db, run):
        assert run.status == job.status == 'queued'
        assert run.failure_reason is None
        assert version.synthesis_run_id == run.id
        advances.append(run.id)
        if starting_status == 'queued' and len(advances) == 1:
            run.status, run.failure_reason, job.status = 'blocked', stop_reason, 'blocked'
        else:
            run.status = job.status = 'completed'
            run.pending_units, run.represented_units = 0, 1
            run.result_text = 'Evidence review completed.'
        db.commit()
        return run

    # The optional requested policy is None. The stored checkpoint has its own routing policy.
    monkeypatch.setattr(synthesis_service, 'create_run', create_run)
    monkeypatch.setattr(synthesis_service, 'advance', advance)
    blocked = assert_execute_state(db_session, command, version, 'blocked')
    run_id = version.synthesis_run_id
    assert run_id is not None
    assert advances == ([run_id] if starting_status == 'queued' else [])
    assert blocked['id'] == str(run_id)
    assert blocked['coverage']['pending'] == 1
    assert blocked['ai_job_keys'] == [job.job_key]
    assert version.error == stop_reason
    assert workspace_service.resume(db_session, command) == {
        'command_id': str(command.id), 'version': version.version, 'state': 'completed',
    }
    db_session.refresh(command)
    db_session.refresh(version)
    db_session.refresh(job)
    assert advances == [run_id] * (2 if starting_status == 'queued' else 1)
    assert command.state == version.execution_state == job.status == 'completed'
    assert version.synthesis_run_id == run_id
    assert command.error is None and version.error is None
    assert version.result['result_text'] == 'Evidence review completed.'
    assert version.result['coverage']['represented'] == 1
    assert version.result['coverage']['pending'] == version.result['coverage']['omitted'] == 0


def test_unknown_worker_intent_persists_block_reason(db_session, make_command):
    command, version = make_command('unknown')
    assert assert_execute_state(db_session, command, version, 'blocked') is None
    assert version.error == 'The intent could not be determined; choose one and run again.'


@pytest.mark.parametrize('error,expected', [
    pytest.param(HTTPException(422, detail={'message': 'z' * 2100}),
                 str({'message': 'z' * 2100})[:2000], id='structured-http-detail'),
    pytest.param(RuntimeError('x' * 2100), ('RuntimeError: ' + 'x' * 2100)[:2000], id='unexpected-error'),
])
def test_execute_records_bounded_dependency_failure(db_session, make_command, monkeypatch, error, expected):
    document_id = uuid4()
    command, version = make_command('claims_from_page', {'document_id': str(document_id), 'page': '37'})

    def reject(db, *, organization_id, document_id: UUID, page):
        assert db is db_session
        assert organization_id == command.organization_id
        assert str(document_id) == version.scope['document_id']
        assert page == 37
        raise error

    monkeypatch.setattr(knowledge_query_service, 'claims_on_page', reject)
    assert assert_execute_state(db_session, command, version, 'failed') is None
    assert version.error == expected
