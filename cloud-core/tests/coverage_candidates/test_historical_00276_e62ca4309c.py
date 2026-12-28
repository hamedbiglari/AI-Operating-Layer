from uuid import uuid4

import pytest


BASE = '/api/v1/ai-center'
HTTPS_REQUIRED = 'Provider URLs must be https:// (they are stored, never fetched by this call)'


def assert_api_error(response, status, message):
    assert response.status_code == status, response.text
    assert response.json()['error']['message'] == message


@pytest.fixture
def routing_policy(client, register_org):
    headers = register_org()['headers']
    provider = client.post(
        f'{BASE}/providers', headers=headers, json={'name': 'Move Step Test Provider'}
    )
    assert provider.status_code == 201, provider.text
    provider_id = provider.json()['id']
    steps = []
    for index in range(3):
        account = client.post(
            f'{BASE}/accounts',
            headers=headers,
            json={'provider_id': provider_id, 'label': f'Account {index}'},
        )
        assert account.status_code == 201, account.text
        steps.append({'account_id': account.json()['id'], 'model': f'model-{index}'})

    response = client.post(
        f'{BASE}/routing-policies',
        headers=headers,
        json={'name': 'Move Step Test Policy', 'mode': 'manual_chain', 'steps': steps},
    )
    assert response.status_code == 201, response.text
    policy = response.json()
    assert [step['position'] for step in policy['steps']] == [0, 1, 2]
    return headers, f"{BASE}/routing-policies/{policy['id']}", policy


@pytest.mark.parametrize(
    ('source', 'destination', 'status', 'message'),
    [
        (3, 0, 404, 'No step at that position'),
        (0, 3, 422, 'position must be between 0 and 2'),
    ],
    ids=['missing-source', 'destination-equals-step-count'],
)
def test_move_step_rejects_invalid_positions_without_mutation(
    client, routing_policy, source, destination, status, message
):
    headers, path, original = routing_policy
    response = client.post(
        f'{path}/steps/{source}/move', headers=headers, json={'position': destination}
    )
    assert_api_error(response, status, message)

    stored = client.get(path, headers=headers)
    assert stored.status_code == 200, stored.text
    assert stored.json() == original


@pytest.mark.parametrize(
    ('source', 'destination', 'expected_order'),
    [(0, 2, (1, 2, 0)), (2, 0, (2, 0, 1))],
    ids=['first-to-last', 'last-to-first'],
)
def test_move_step_persists_reordered_steps(
    client, routing_policy, source, destination, expected_order
):
    headers, path, original = routing_policy
    expected_steps = [
        dict(original['steps'][old_position], position=new_position)
        for new_position, old_position in enumerate(expected_order)
    ]
    expected = dict(original, steps=expected_steps)
    response = client.post(
        f'{path}/steps/{source}/move', headers=headers, json={'position': destination}
    )
    assert response.status_code == 200, response.text
    assert response.json() == expected

    stored = client.get(path, headers=headers)
    assert stored.status_code == 200, stored.text
    assert stored.json() == expected


def discovery_items(client, headers, **params):
    response = client.get(f'{BASE}/discovery', headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()['items']


@pytest.fixture
def discovery_entry(client, register_org):
    headers = register_org()['headers']
    imported = client.post(f'{BASE}/discovery/import-seed', headers=headers)
    assert imported.status_code == 200, imported.text
    entries = discovery_items(client, headers)
    assert entries
    return headers, entries[0]


def assert_discovery_unchanged(client, headers, original):
    entries = discovery_items(client, headers, search=original['name'])
    assert [entry for entry in entries if entry['id'] == original['id']] == [original]


@pytest.mark.parametrize(
    ('field', 'value', 'message'),
    [
        ('status', 'unsupported', 'Unknown discovery status'),
        ('official_url', 'http://catalog.example.invalid', HTTPS_REQUIRED),
        ('api_url', 'http://api.example.invalid', HTTPS_REQUIRED),
        ('documentation_url', 'http://docs.example.invalid', HTTPS_REQUIRED),
    ],
)
def test_verify_discovery_rejects_bad_evidence_without_mutation(
    client, discovery_entry, field, value, message
):
    headers, original = discovery_entry
    payload = {'status': 'identified', 'verification_notes': 'Attempted verification'}
    payload[field] = value
    response = client.patch(
        f"{BASE}/discovery/{original['id']}", headers=headers, json=payload
    )
    assert_api_error(response, 422, message)
    assert_discovery_unchanged(client, headers, original)


def test_verify_discovery_hides_foreign_and_missing_entries(client, register_org, discovery_entry):
    owner_headers, original = discovery_entry
    foreign_headers = register_org()['headers']
    payload = {'status': 'identified', 'verification_notes': 'Attempted verification'}

    for entry_id in (original['id'], str(uuid4())):
        response = client.patch(
            f'{BASE}/discovery/{entry_id}', headers=foreign_headers, json=payload
        )
        assert_api_error(response, 404, 'AIDiscoveryEntry not found')
        assert response.json()['error']['code'] == 'NOT_FOUND'

    assert_discovery_unchanged(client, owner_headers, original)
