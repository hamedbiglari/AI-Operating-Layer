"""Database regressions for agent task handoffs and adjacent API contracts."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.agent_network import AgentHandoff, AgentMessage, AgentTask
from app.models.ai_center import AIWorkingMemory
from app.services import ai_memory_service


NETWORK = '/api/v1/agent-network'


def create(client, headers, path, **body):
    response = client.post(f'{NETWORK}{path}', headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def create_agent(client, headers, name):
    return create(client, headers, '/agents', name=name, agent_type='research')


def assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    body = response.json()
    assert body['error'] == {'code': code, 'message': message}
    assert isinstance(body['request_id'], str) and body['request_id']


@pytest.fixture
def owner(register_org):
    return register_org()


@pytest.fixture
def handoff_setup(client, db_session, owner):
    headers = owner['headers']
    sender = create_agent(client, headers, 'Researcher')
    receiver = create_agent(client, headers, 'Reviewer')
    session = create(client, headers, '/sessions', session_key='research', goal='Review evidence')
    session_id = session['id']
    created = create(
        client, headers, f'/sessions/{session_id}/tasks',
        task_key='collect', task_type='collect_evidence',
    )
    task = db_session.get(AgentTask, UUID(created['id']))
    body = {'from_agent_id': sender['id'], 'to_agent_id': receiver['id']}
    return task, body


@pytest.mark.parametrize(
    ('initial_status', 'expected_status'),
    [('running', 'handed_off'), ('completed', 'completed')],
)
def test_handoff_persists_checkpoint_and_message(
    client, db_session, owner, handoff_setup, monkeypatch, initial_status, expected_status,
):
    monkeypatch.setattr(ai_memory_service.walrus, 'mirror_write', lambda *_args: False)
    task, body = handoff_setup
    task.status = initial_status
    if initial_status == 'completed':
        task.output_ref = {'findings': {'documents_reviewed': 3}}
        task.ai_execution_ids = [str(uuid4())]
    db_session.flush()

    reason = 'ready_for_review'
    result = create(
        client, owner['headers'], f'/sessions/{task.session_id}/tasks/{task.id}/handoff',
        **body, reason=reason,
    )
    db_session.expire_all()
    assert task.status == expected_status
    handoff = db_session.get(AgentHandoff, UUID(result['id']))
    memory = db_session.get(AIWorkingMemory, UUID(result['working_memory_id']))
    message = db_session.execute(
        select(AgentMessage).where(
            AgentMessage.task_id == task.id, AgentMessage.message_type == 'handoff',
        )
    ).scalar_one()

    assert result['status'] == handoff.status == 'pending'
    assert handoff.organization_id == memory.organization_id == message.organization_id == task.organization_id
    assert handoff.session_id == message.session_id == task.session_id
    assert str(handoff.from_agent_id) == str(message.from_agent_id) == body['from_agent_id']
    assert str(handoff.to_agent_id) == str(message.to_agent_id) == body['to_agent_id']
    assert handoff.reason == reason
    assert handoff.working_memory_id == memory.id
    assert memory.kind == 'ai_handoff'
    assert memory.content == handoff.package
    assert memory.content['task_id'] == str(task.id)
    assert memory.content['session_key'] == 'research'
    assert memory.content['goal'] == 'Review evidence'
    assert memory.content['handoff_reason'] == reason
    assert memory.content['findings'] == (task.output_ref or {}).get('findings', {})
    assert memory.content['previous_ai_execution_ids'] == (task.ai_execution_ids or [])
    assert message.status == 'sent'
    assert message.payload_reference == {'handoff_id': result['id']}
    assert message.memory_references == [result['working_memory_id']]


@pytest.mark.parametrize(
    'scenario',
    ['different_session', 'created_task', 'missing_sender', 'missing_receiver', 'foreign_receiver'],
)
def test_rejected_handoff_leaves_no_records(
    client, db_session, owner, register_org, handoff_setup, monkeypatch, scenario,
):
    monkeypatch.setattr(ai_memory_service.walrus, 'mirror_write', lambda *_args: False)
    task, body = handoff_setup
    headers = owner['headers']
    session_id = task.session_id
    initial_status = 'created' if scenario == 'created_task' else 'running'
    task.status = initial_status
    db_session.flush()

    if scenario == 'different_session':
        session_id = create(client, headers, '/sessions', session_key='unrelated')['id']
    elif scenario == 'missing_sender':
        body['from_agent_id'] = str(uuid4())
    elif scenario == 'missing_receiver':
        body['to_agent_id'] = str(uuid4())
    elif scenario == 'foreign_receiver':
        foreign_owner = register_org()
        body['to_agent_id'] = create_agent(client, foreign_owner['headers'], 'Foreign reviewer')['id']

    response = client.post(
        f'{NETWORK}/sessions/{session_id}/tasks/{task.id}/handoff', headers=headers, json=body,
    )
    if scenario == 'created_task':
        assert_error(response, 409, 'CONFLICT', 'cannot hand off a task in status created')
    else:
        assert_error(response, 404, 'NOT_FOUND', 'Not found.')

    db_session.refresh(task)
    assert task.status == initial_status
    for model in (AgentHandoff, AgentMessage, AIWorkingMemory):
        assert db_session.scalars(
            select(model.id).where(model.organization_id == task.organization_id)
        ).first() is None


@pytest.mark.parametrize('field', ['endpoint_url', 'allowed_ai_accounts', 'status'])
def test_patch_agent_rejects_invalid_changes_without_partial_update(client, owner, field):
    headers = owner['headers']
    original = create_agent(client, headers, 'Original')
    account_id = str(uuid4())
    invalid = {
        'endpoint_url': 'ftp://agent.invalid/resource',
        'allowed_ai_accounts': [account_id],
        'status': 'invalid-status',
    }
    path = f'{NETWORK}/agents/{original["id"]}'
    response = client.patch(path, headers=headers, json={'name': 'Changed', field: invalid[field]})
    if field == 'endpoint_url':
        assert_error(
            response, 422, 'VALIDATION_ERROR',
            "Agent endpoint rejected: Scheme 'ftp' is not permitted; only http and https are fetched",
        )
    elif field == 'allowed_ai_accounts':
        assert_error(response, 422, 'VALIDATION_ERROR', f'Unknown AI accounts: {account_id}')
    else:
        assert_error(response, 422, 'VALIDATION_ERROR', 'Request validation failed')
        assert any(detail['loc'] == ['body', 'status'] for detail in response.json()['details'])

    saved = client.get(path, headers=headers)
    assert saved.status_code == 200, saved.text
    assert {key: saved.json()[key] for key in original} == original


def test_agent_reads_and_writes_hide_cross_tenant_records(client, owner, register_org):
    headers = owner['headers']
    foreign_headers = register_org()['headers']
    agent = create_agent(client, headers, 'Private researcher')
    path = f'{NETWORK}/agents/{agent["id"]}'

    assert_error(client.get(path, headers=foreign_headers), 404, 'NOT_FOUND', 'Not found.')
    response = client.patch(path, headers=foreign_headers, json={'name': 'Changed'})
    assert_error(response, 404, 'NOT_FOUND', 'Not found.')
    saved = client.get(path, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()['name'] == agent['name']


@pytest.mark.parametrize('with_profile', [False, True])
def test_get_session_returns_stored_context_and_hides_other_tenants(
    client, owner, register_org, with_profile,
):
    headers = owner['headers']
    params = {'session_key': 'review', 'goal': 'Check findings'}
    expected_context = None
    if with_profile:
        profile = create(client, headers, '/memory-profiles', name='Review memory', scope='project')
        params['memory_profile_id'] = profile['id']
        expected_context = {'memory_profile_id': profile['id']}
    session = create(client, headers, '/sessions', **params)
    path = f'{NETWORK}/sessions/{session["id"]}'

    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()['id'] == session['id']
    assert response.json()['session_key'] == params['session_key']
    assert response.json()['goal'] == params['goal']
    assert response.json()['context'] == expected_context
    foreign_response = client.get(path, headers=register_org()['headers'])
    assert_error(foreign_response, 404, 'NOT_FOUND', 'Not found.')
