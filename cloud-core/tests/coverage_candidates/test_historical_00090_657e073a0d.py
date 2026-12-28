from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.ai_center import AIDiscoveryEntry, AIJob, AIRoutingPolicy, AIWorkingMemory
from app.workers.tasks import run_ai_job


BASE = '/api/v1/ai-center'


def assert_api_error(response, status, code, message):
    assert response.status_code == status, response.text
    payload = response.json()
    assert payload['error'] == {'code': code, 'message': message}
    assert payload['request_id']


@pytest.fixture
def owner(register_org):
    return register_org()


@pytest.fixture
def dispatched_jobs(monkeypatch):
    dispatched = []
    monkeypatch.setattr(run_ai_job, 'delay', dispatched.append)
    return dispatched


@pytest.fixture
def make_job(db_session, owner):
    organization_id = UUID(owner['organization']['id'])
    policy = AIRoutingPolicy(
        organization_id=organization_id, name='Control regression', mode='manual_single'
    )
    db_session.add(policy)
    db_session.flush()

    def create(*, status='queued', chat=False, deleted=False):
        now = datetime.now(timezone.utc)
        job = AIJob(
            organization_id=organization_id,
            job_key='control-regression',
            goal='Exercise manual job control',
            policy_id=policy.id,
            status=status,
            stage='chat' if chat else None,
            created_by_user_id=UUID(owner['user']['id']),
            chat_conversation_id=uuid4() if chat else None,
            chat_deleted_at=now if deleted else None,
            resume_after=now + timedelta(minutes=5) if status == 'blocked' else None,
            auto_resume_count=3,
        )
        db_session.add(job)
        db_session.commit()
        return job

    return create


def post_control(client, owner, job, **body):
    return client.post(f'{BASE}/jobs/{job.job_key}/control', headers=owner['headers'], json=body)


def next_actions(db_session, job):
    return db_session.scalars(
        select(AIWorkingMemory).where(
            AIWorkingMemory.organization_id == job.organization_id,
            AIWorkingMemory.job_key == job.job_key,
            AIWorkingMemory.kind == 'next_action',
        )
    ).all()


@pytest.mark.parametrize(('initial_status', 'chat'), [('blocked', True), ('paused', False)])
def test_control_job_resume_resets_retry_allowance_and_dispatches(
    client, db_session, owner, make_job, dispatched_jobs, initial_status, chat
):
    job = make_job(status=initial_status, chat=chat)

    response = post_control(client, owner, job, action='resume')

    assert response.status_code == 202, response.text
    body = response.json()
    assert body['id'] == str(job.id)
    assert body['status'] == 'queued'
    assert body['auto_resume_count'] == 0
    assert body['resume_after'] is None
    db_session.refresh(job)
    assert (job.status, job.auto_resume_count, job.resume_after) == ('queued', 0, None)
    assert dispatched_jobs == [str(job.id)]


def test_control_job_rejects_resume_of_running_job(
    client, db_session, owner, make_job, dispatched_jobs
):
    job = make_job(status='running')

    response = post_control(client, owner, job, action='resume')

    assert_api_error(
        response, 409, 'CONFLICT', 'Job is running; only a paused or blocked job can be resumed'
    )
    db_session.refresh(job)
    assert (job.status, job.auto_resume_count) == ('running', 3)
    assert dispatched_jobs == []


def test_control_job_rejects_deleted_chat_before_processing_action(
    client, db_session, owner, make_job, dispatched_jobs
):
    job = make_job(status='cancelled', chat=True, deleted=True)
    deleted_at = job.chat_deleted_at

    response = post_control(client, owner, job, action='resume')

    assert_api_error(response, 404, 'NOT_FOUND', 'Job not found')
    db_session.refresh(job)
    assert (job.status, job.chat_deleted_at, job.auto_resume_count) == ('cancelled', deleted_at, 3)
    assert dispatched_jobs == []
    assert next_actions(db_session, job) == []


@pytest.mark.parametrize(
    ('include_account', 'message'),
    [
        (False, 'switch needs account_id'),
        (True, "that account is not part of this job's routing policy"),
    ],
    ids=['missing-account', 'account-outside-policy'],
)
def test_control_job_rejects_invalid_switch(
    client, db_session, owner, make_job, dispatched_jobs, include_account, message
):
    job = make_job()
    body = {'action': 'switch'}
    if include_account:
        body['account_id'] = str(uuid4())

    response = post_control(client, owner, job, **body)

    assert_api_error(response, 422, 'VALIDATION_ERROR', message)
    db_session.refresh(job)
    assert job.status == 'queued'
    assert job.forced_account_id is None
    assert next_actions(db_session, job) == []
    assert dispatched_jobs == []


def test_control_job_pause_persists_status_and_next_action(
    client, db_session, owner, make_job, dispatched_jobs
):
    job = make_job()

    response = post_control(client, owner, job, action='pause')

    assert response.status_code == 202, response.text
    assert response.json()['status'] == 'paused'
    db_session.refresh(job)
    assert job.status == 'paused'
    entry, = next_actions(db_session, job)
    assert entry.created_by == 'user'
    assert entry.content['action'] == 'pause'
    assert entry.content['account_id'] is None
    assert dispatched_jobs == []


@pytest.fixture
def discovery_entry(db_session, owner):
    entry = AIDiscoveryEntry(
        organization_id=UUID(owner['organization']['id']),
        name='Example Catalog',
        canonical_name='example catalog',
        proposed_types=[],
        classification_basis='Regression fixture',
        status='discovered',
        discovery_source='pytest',
        verification_notes='Original notes',
    )
    db_session.add(entry)
    db_session.commit()
    return entry


def discovery_state(entry):
    return (
        entry.status,
        entry.official_url,
        entry.api_url,
        entry.documentation_url,
        entry.verification_notes,
        entry.last_verified_at,
    )


@pytest.mark.parametrize(
    ('field', 'value', 'message'),
    [
        ('status', 'unsupported', 'Unknown discovery status'),
        ('official_url', 'http://catalog.example.invalid', 'Provider URLs must be https://'),
        ('api_url', 'http://api.example.invalid', 'Provider URLs must be https://'),
        ('documentation_url', 'http://docs.example.invalid', 'Provider URLs must be https://'),
    ],
)
def test_verify_discovery_rejects_bad_evidence_without_mutation(
    client, db_session, owner, discovery_entry, field, value, message
):
    before = discovery_state(discovery_entry)
    body = {'status': 'identified', 'verification_notes': 'Attempted verification'}
    body[field] = value

    response = client.patch(
        f'{BASE}/discovery/{discovery_entry.id}', headers=owner['headers'], json=body
    )

    if field != 'status':
        message += ' (they are stored, never fetched by this call)'
    assert_api_error(response, 422, 'VALIDATION_ERROR', message)
    db_session.refresh(discovery_entry)
    assert discovery_state(discovery_entry) == before


def test_verify_discovery_hides_foreign_and_missing_entries(
    client, db_session, register_org, discovery_entry
):
    other_owner = register_org()
    before = discovery_state(discovery_entry)
    body = {'status': 'identified', 'verification_notes': 'Attempted verification'}

    for entry_id in (discovery_entry.id, uuid4()):
        response = client.patch(
            f'{BASE}/discovery/{entry_id}', headers=other_owner['headers'], json=body
        )
        assert_api_error(response, 404, 'NOT_FOUND', 'AIDiscoveryEntry not found')

    db_session.refresh(discovery_entry)
    assert discovery_state(discovery_entry) == before
