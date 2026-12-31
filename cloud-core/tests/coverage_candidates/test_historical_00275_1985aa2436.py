from uuid import UUID, uuid4

import pytest

from app.models.agent_network import AgentTask
from app.models.ai_center import AIRoutingPolicy


NETWORK = '/api/v1/agent-network'


def _create(client, headers, path, **body):
    response = client.post(f'{NETWORK}{path}', headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    payload = response.json()
    assert payload['error'] == {'code': code, 'message': message}
    assert payload['request_id']


def _create_agent(client, headers):
    return _create(client, headers, '/agents', name='Research agent', agent_type='research')


@pytest.mark.parametrize('field', ['endpoint_url', 'allowed_ai_accounts', 'status'])
def test_patch_agent_rejects_invalid_changes_without_partial_update(client, register_org, field):
    headers = register_org()['headers']
    agent = _create_agent(client, headers)
    path = f"{NETWORK}/agents/{agent['id']}"
    unknown_account = str(uuid4())
    invalid_values = {
        'endpoint_url': 'https://user:password@example.invalid/',
        'allowed_ai_accounts': [unknown_account],
        'status': 'invalid-status',
    }

    response = client.patch(path, headers=headers, json={'name': 'Changed name', field: invalid_values[field]})

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload['error']['code'] == 'VALIDATION_ERROR'
    if field == 'status':
        assert payload['error']['message'] == 'Request validation failed'
        assert any(detail['loc'] == ['body', 'status'] for detail in payload['details'])
    elif field == 'allowed_ai_accounts':
        assert payload['error']['message'] == f'Unknown AI accounts: {unknown_account}'
    else:
        assert payload['error']['message'].startswith('Agent endpoint rejected: ')
    persisted = client.get(path, headers=headers)
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()['name'] == agent['name']
    assert persisted.json()[field] == agent[field]


def test_agent_reads_and_writes_hide_cross_tenant_records(client, register_org):
    owner = register_org()['headers']
    outsider = register_org()['headers']
    agent = _create_agent(client, owner)
    path = f"{NETWORK}/agents/{agent['id']}"

    _assert_error(client.get(path, headers=outsider), 404, 'NOT_FOUND', 'Not found.')
    response = client.patch(path, headers=outsider, json={'name': 'Unauthorized rename'})
    _assert_error(response, 404, 'NOT_FOUND', 'Not found.')
    persisted = client.get(path, headers=owner)
    assert persisted.status_code == 200, persisted.text
    assert persisted.json()['name'] == agent['name']


@pytest.mark.parametrize('with_profile', [False, True])
def test_get_session_returns_stored_context_and_hides_other_tenants(client, register_org, with_profile):
    owner = register_org()['headers']
    outsider = register_org()['headers']
    body = {'session_key': 'review-session', 'goal': 'Review source material'}
    expected_context = None
    if with_profile:
        profile = _create(client, owner, '/memory-profiles', name='Review memory')
        body['memory_profile_id'] = profile['id']
        expected_context = {'memory_profile_id': profile['id']}
    session = _create(client, owner, '/sessions', **body)
    path = f"{NETWORK}/sessions/{session['id']}"

    response = client.get(path, headers=owner)
    assert response.status_code == 200, response.text
    stored = response.json()
    assert stored['id'] == session['id']
    assert stored['session_key'] == body['session_key']
    assert stored['goal'] == body['goal']
    assert stored['status'] == session['status']
    assert stored['context'] == expected_context
    _assert_error(client.get(path, headers=outsider), 404, 'NOT_FOUND', 'Not found.')


@pytest.mark.parametrize('failure', ['foreign_agent', 'completed_task', 'unbound_memory'])
def test_run_task_maps_execution_errors(client, register_org, db_session, failure):
    org = register_org()
    headers = org['headers']
    policy = AIRoutingPolicy(
        organization_id=UUID(org['organization']['id']),
        name='Regression policy',
        mode='manual_chain',
    )
    db_session.add(policy)
    db_session.commit()

    agent_headers = register_org()['headers'] if failure == 'foreign_agent' else headers
    agent = _create_agent(client, agent_headers)
    session_body = {'session_key': 'execution-regression'}
    if failure == 'unbound_memory':
        profile = _create(client, headers, '/memory-profiles', name='Restricted memory')
        session_body['memory_profile_id'] = profile['id']
    session = _create(client, headers, '/sessions', **session_body)
    tasks_path = f"/sessions/{session['id']}/tasks"
    task = _create(client, headers, tasks_path, task_type='research', task_key='review-source')
    task_id = UUID(task['id'])
    row = db_session.get(AgentTask, task_id)
    if failure == 'completed_task':
        row.status = 'completed'
        row.assigned_agent_id = UUID(agent['id'])
        db_session.commit()
    initial_status = row.status
    initial_agent_id = row.assigned_agent_id

    response = client.post(
        f'{NETWORK}{tasks_path}/{task_id}/run',
        headers=headers,
        json={'agent_id': agent['id'], 'routing_policy_id': str(policy.id), 'prompt': 'Review the source.'},
    )

    if failure == 'foreign_agent':
        _assert_error(response, 404, 'NOT_FOUND', 'Not found.')
    elif failure == 'completed_task':
        _assert_error(response, 409, 'CONFLICT', f'agent task {task_id}: completed → running is not allowed')
    else:
        message = f"agent {agent['id']} has no read access to memory profile {profile['id']}"
        _assert_error(response, 403, 'FORBIDDEN', message)
    db_session.refresh(row)
    assert row.status == initial_status
    assert row.assigned_agent_id == initial_agent_id
    assert row.started_at is None
    assert not row.ai_execution_ids
