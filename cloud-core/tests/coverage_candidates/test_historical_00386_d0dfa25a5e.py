from datetime import datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.ai_center import AIWorkingMemory
from app.services.ai_job_service import create_job, request_control


@pytest.fixture
def control_job(client, db_session, funded_register_org):
    org = funded_register_org()
    headers = org['headers']
    base = '/api/v1/ai-center'
    provider = client.post(
        f'{base}/providers',
        headers=headers,
        json={
            'name': 'Control Test Provider',
            'adapter_key': 'anthropic',
            'official_url': 'https://example.com',
        },
    )
    assert provider.status_code == 201, provider.text

    account_ids = []
    for label in ('Primary', 'Alternate', 'Outside policy'):
        account = client.post(
            f'{base}/accounts',
            headers=headers,
            json={'provider_id': provider.json()['id'], 'label': label},
        )
        assert account.status_code == 201, account.text
        account_ids.append(account.json()['id'])

    policy = client.post(
        f'{base}/routing-policies',
        headers=headers,
        json={
            'name': 'Control Test Policy',
            'mode': 'priority_pool',
            'steps': [
                {'account_id': account_id, 'model': 'test-model'}
                for account_id in account_ids[:2]
            ],
        },
    )
    assert policy.status_code == 201, policy.text

    job, created = create_job(
        db_session,
        organization_id=UUID(org['organization']['id']),
        job_key=f'control-{uuid4().hex}',
        goal='Verify job control persistence',
        policy_id=UUID(policy.json()['id']),
        items=[{'key': 'item-1', 'prompt': 'Test item'}],
    )
    assert created is True
    return job, UUID(account_ids[1]), UUID(account_ids[2])


def next_actions(db_session, job):
    return db_session.scalars(
        select(AIWorkingMemory).where(
            AIWorkingMemory.organization_id == job.organization_id,
            AIWorkingMemory.job_key == job.job_key,
            AIWorkingMemory.kind == 'next_action',
        )
    ).all()


@pytest.mark.parametrize(
    ('action', 'initial_status', 'expected_status'),
    [
        ('pause', 'running', 'pause_requested'),
        ('pause', 'queued', 'paused'),
        ('pause', 'paused', 'paused'),
        ('cancel', 'running', 'cancel_requested'),
        ('cancel', 'queued', 'cancelled'),
        ('resume', 'queued', 'queued'),
    ],
)
def test_request_control_persists_status_and_next_action(
    db_session, control_job, action, initial_status, expected_status
):
    job, _, _ = control_job
    job.status = initial_status
    db_session.commit()

    assert request_control(db_session, job, action) is job

    db_session.refresh(job)
    assert job.status == expected_status
    assert job.forced_account_id is None
    action_record, = next_actions(db_session, job)
    assert action_record.created_by == 'user'
    assert action_record.content['action'] == action
    assert action_record.content['account_id'] is None
    assert datetime.fromisoformat(action_record.content['at']).utcoffset() is not None


def test_request_control_switch_persists_account_and_next_action(db_session, control_job):
    job, alternate_id, _ = control_job

    assert request_control(db_session, job, 'switch', account_id=alternate_id) is job

    db_session.refresh(job)
    assert job.status == 'queued'
    assert job.forced_account_id == alternate_id
    action_record, = next_actions(db_session, job)
    assert action_record.created_by == 'user'
    assert action_record.content['action'] == 'switch'
    assert action_record.content['account_id'] == str(alternate_id)


def test_request_control_rejects_account_outside_routing_policy(db_session, control_job):
    job, alternate_id, outside_id = control_job
    job.forced_account_id = alternate_id
    db_session.commit()

    with pytest.raises(ValueError, match="that account is not part of this job's routing policy"):
        request_control(db_session, job, 'switch', account_id=outside_id)

    assert job.forced_account_id == alternate_id
    assert job.status == 'queued'
    assert next_actions(db_session, job) == []
    db_session.refresh(job)
    assert job.forced_account_id == alternate_id
    assert job.status == 'queued'
