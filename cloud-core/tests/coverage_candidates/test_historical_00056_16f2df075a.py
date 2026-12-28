import socket
from uuid import UUID, uuid4

import pytest

from app.ingestion import url_source
from app.models.agent_network import AgentDefinition, AgentSession
from app.models.ai_center import AIProvider, AIProviderAccount


AGENTS = '/api/v1/agent-network/agents'
SESSIONS = '/api/v1/agent-network/sessions'
ENDPOINT = 'https://agent.example.test/run'


def assert_not_found(response):
    assert response.status_code == 404, response.text
    assert response.json()['error'] == {
        'code': 'NOT_FOUND',
        'message': 'Not found.',
    }


def create_account(db_session, organization):
    organization_id = UUID(organization['organization']['id'])
    provider = AIProvider(
        organization_id=organization_id,
        name='Regression Provider',
        canonical_name='regression-provider',
    )
    db_session.add(provider)
    db_session.flush()
    account = AIProviderAccount(
        organization_id=organization_id,
        provider_id=provider.id,
        label='Regression Account',
    )
    db_session.add(account)
    db_session.flush()
    return str(account.id)


@pytest.fixture
def endpoint_dns(monkeypatch):
    lookups = []

    def getaddrinfo(host, port, *, proto):
        assert proto == socket.IPPROTO_TCP
        lookups.append((host, port))
        address = {
            'agent.example.test': '8.8.8.8',
            'private.example.test': '127.0.0.1',
        }[host]
        return [(socket.AF_INET, socket.SOCK_STREAM, proto, '', (address, port))]

    monkeypatch.setattr(url_source.socket, 'getaddrinfo', getaddrinfo)
    return lookups


@pytest.fixture
def agent(client, register_org):
    owner = register_org()
    response = client.post(
        AGENTS,
        headers=owner['headers'],
        json={
            'name': 'Research Agent',
            'agent_type': 'research',
            'protocol': 'rest',
            'description': 'Original description',
            'capabilities': ['research'],
            'notes': 'Original notes',
        },
    )
    assert response.status_code == 201, response.text
    return owner, response.json()


def test_patch_agent_persists_endpoint_accounts_and_other_changes(
    client, db_session, agent, endpoint_dns
):
    owner, original = agent
    account_id = create_account(db_session, owner)
    changes = {
        'name': 'Evidence Agent',
        'status': 'active',
        'endpoint_url': ENDPOINT,
        'allowed_ai_accounts': [account_id],
        'allowed_tools': ['search'],
    }
    response = client.patch(
        f'{AGENTS}/{original["id"]}', headers=owner['headers'], json=changes
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert {key: updated[key] for key in changes} == changes
    for key in ('id', 'description', 'agent_type', 'protocol', 'capabilities', 'notes'):
        assert updated[key] == original[key]
    assert endpoint_dns == [('agent.example.test', 443)]

    db_session.expire_all()
    row = db_session.get(AgentDefinition, UUID(original['id']))
    assert row is not None
    assert {key: getattr(row, key) for key in changes} == changes


@pytest.mark.parametrize('change_notes', [False, True])
def test_patch_agent_ignores_null_fields(client, db_session, agent, endpoint_dns, change_notes):
    owner, original = agent
    account_id = create_account(db_session, owner)
    url = f'{AGENTS}/{original["id"]}'
    headers = owner['headers']
    initial = client.patch(
        url, headers=headers,
        json={'endpoint_url': ENDPOINT, 'allowed_ai_accounts': [account_id]},
    )
    assert initial.status_code == 200, initial.text
    endpoint_dns.clear()

    payload = {'endpoint_url': None, 'allowed_ai_accounts': None, 'description': None}
    expected_notes = original['notes']
    if change_notes:
        expected_notes = 'Updated notes'
        payload['notes'] = expected_notes
    response = client.patch(url, headers=headers, json=payload)

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated['endpoint_url'] == ENDPOINT
    assert updated['allowed_ai_accounts'] == [account_id]
    assert updated['description'] == original['description']
    assert updated['notes'] == expected_notes
    assert endpoint_dns == []
    db_session.expire_all()
    row = db_session.get(AgentDefinition, UUID(original['id']))
    assert row is not None
    assert (row.endpoint_url, row.allowed_ai_accounts, row.description, row.notes) == (
        ENDPOINT, [account_id], original['description'], expected_notes
    )


@pytest.mark.parametrize('field', ['endpoint_url', 'allowed_ai_accounts', 'status'])
def test_patch_agent_rejects_invalid_changes_without_partial_update(
    client, db_session, register_org, agent, endpoint_dns, field
):
    owner, original = agent
    changes = {'name': 'Must not be persisted'}
    if field == 'endpoint_url':
        changes[field] = 'https://private.example.test/run'
    elif field == 'allowed_ai_accounts':
        foreign_account_id = create_account(db_session, register_org())
        changes[field] = [foreign_account_id]
    else:
        changes[field] = 'retired'

    url = f'{AGENTS}/{original["id"]}'
    response = client.patch(url, headers=owner['headers'], json=changes)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body['error']['code'] == 'VALIDATION_ERROR'
    if field == 'endpoint_url':
        assert body['error']['message'].startswith('Agent endpoint rejected:')
        assert 'loopback' in body['error']['message']
        assert endpoint_dns == [('private.example.test', 443)]
    elif field == 'allowed_ai_accounts':
        assert body['error']['message'] == f'Unknown AI accounts: {foreign_account_id}'
    else:
        assert body['error']['message'] == 'Request validation failed'
        assert any(detail['loc'] == ['body', 'status'] for detail in body['details'])

    db_session.expire_all()
    readback = client.get(url, headers=owner['headers'])
    assert readback.status_code == 200, readback.text
    assert {key: readback.json()[key] for key in original} == original


def test_agent_reads_and_writes_hide_cross_tenant_records(client, register_org, agent):
    owner, original = agent
    outsider = register_org()
    url = f'{AGENTS}/{original["id"]}'

    assert_not_found(client.get(url, headers=outsider['headers']))
    assert_not_found(client.patch(
        url, headers=outsider['headers'], json={'status': 'disabled'}
    ))

    response = client.get(url, headers=owner['headers'])
    assert response.status_code == 200, response.text
    assert response.json()['status'] == original['status']


@pytest.mark.parametrize('same_tenant', [True, False])
def test_get_session_returns_stored_context_and_hides_other_tenants(
    client, db_session, register_org, same_tenant
):
    owner = register_org()
    context = {'memory_profile_id': str(uuid4())}
    session = AgentSession(
        organization_id=UUID(owner['organization']['id']),
        session_key='research-session',
        goal='Collect evidence',
        context=context,
    )
    db_session.add(session)
    db_session.flush()
    session_id = str(session.id)
    requester = owner if same_tenant else register_org()

    response = client.get(f'{SESSIONS}/{session_id}', headers=requester['headers'])

    if same_tenant:
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['id'] == session_id
        assert body['session_key'] == 'research-session'
        assert body['goal'] == 'Collect evidence'
        assert body['status'] == 'active'
        assert body['context'] == context
    else:
        assert_not_found(response)
