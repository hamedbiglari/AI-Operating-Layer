from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.ai_center import AIDiscoveryEntry


DISCOVERY_URL = '/api/v1/ai-center/discovery'


@pytest.fixture
def discovery_catalog(db_session, register_org):
    owner = register_org()
    other_owner = register_org()

    def add_entry(org, name, proposed_types, status):
        entry = AIDiscoveryEntry(
            organization_id=UUID(org['organization']['id']),
            name=name,
            canonical_name=name.lower(),
            proposed_types=proposed_types,
            classification_basis='Manual test classification',
            status=status,
            discovery_source='Test catalog',
        )
        db_session.add(entry)
        return entry

    entries = {
        'atlas': add_entry(owner, 'Atlas Research', ['APPLICATION', 'RESEARCH_TOOL'], 'identified'),
        'beacon': add_entry(owner, 'Beacon Research', ['RESEARCH_TOOL'], 'discovered'),
        'cedar': add_entry(owner, 'Cedar Research', ['APPLICATION'], 'identified'),
        'delta': add_entry(owner, 'Delta Research', ['RESEARCH_TOOL'], 'identified'),
        'foreign': add_entry(other_owner, 'Atlas Research', ['RESEARCH_TOOL'], 'identified'),
    }
    db_session.flush()
    return owner['headers'], entries


@pytest.mark.parametrize(
    ('filters', 'expected_keys'),
    [
        ({}, ['atlas', 'beacon', 'cedar', 'delta']),
        ({'type': 'RESEARCH_TOOL'}, ['atlas', 'beacon', 'delta']),
        ({'status': 'identified'}, ['atlas', 'cedar', 'delta']),
        ({'type': 'RESEARCH_TOOL', 'status': 'identified'}, ['atlas', 'delta']),
        ({'type': 'RESEARCH_TOOL', 'status': 'identified', 'search': 'LaS'}, ['atlas']),
        ({'type': 'RESEARCH_TOOL', 'status': 'identified', 'search': 'Beacon'}, []),
    ],
    ids=['unfiltered', 'type-only', 'status-only', 'intersection', 'with-search', 'no-match'],
)
def test_list_discovery_filters_tenant_catalog(client, discovery_catalog, filters, expected_keys):
    headers, entries = discovery_catalog
    response = client.get(DISCOVERY_URL, headers=headers, params=filters)

    assert response.status_code == 200, response.text
    page = response.json()
    assert page['total'] == len(expected_keys)
    assert page['limit'] == 50
    assert page['offset'] == 0
    assert [
        (item['id'], item['name'], item['proposed_types'], item['status'])
        for item in page['items']
    ] == [
        (str(entries[key].id), entries[key].name, entries[key].proposed_types, entries[key].status)
        for key in expected_keys
    ]


def test_list_discovery_applies_offset_after_filtering(client, discovery_catalog):
    headers, entries = discovery_catalog
    response = client.get(
        DISCOVERY_URL,
        headers=headers,
        params={'type': 'RESEARCH_TOOL', 'status': 'identified', 'limit': 1, 'offset': 1},
    )

    assert response.status_code == 200, response.text
    page = response.json()
    assert (page['total'], page['limit'], page['offset']) == (2, 1, 1)
    assert [item['id'] for item in page['items']] == [str(entries['delta'].id)]


def _verification_fields(db_session, entry_id):
    return tuple(db_session.execute(
        select(
            AIDiscoveryEntry.status,
            AIDiscoveryEntry.official_url,
            AIDiscoveryEntry.api_url,
            AIDiscoveryEntry.documentation_url,
            AIDiscoveryEntry.verification_notes,
            AIDiscoveryEntry.last_verified_at,
        ).where(AIDiscoveryEntry.id == entry_id)
    ).one())


HTTPS_ERROR = 'Provider URLs must be https:// (they are stored, never fetched by this call)'


@pytest.mark.parametrize(
    ('field', 'value', 'message'),
    [
        ('status', 'unsupported', 'Unknown discovery status'),
        ('official_url', 'http://catalog.example.invalid', HTTPS_ERROR),
        ('api_url', 'http://api.example.invalid', HTTPS_ERROR),
        ('documentation_url', 'http://docs.example.invalid', HTTPS_ERROR),
    ],
    ids=['status', 'official-url', 'api-url', 'documentation-url'],
)
def test_verify_discovery_rejects_bad_evidence_without_mutation(
    client, db_session, discovery_catalog, field, value, message,
):
    headers, entries = discovery_catalog
    entry_id = entries['beacon'].id
    before = _verification_fields(db_session, entry_id)
    payload = {'status': 'identified', 'verification_notes': 'Reviewed catalog evidence'}
    payload[field] = value

    response = client.patch(f'{DISCOVERY_URL}/{entry_id}', headers=headers, json=payload)

    assert response.status_code == 422, response.text
    assert response.json()['error'] == {'code': 'VALIDATION_ERROR', 'message': message}
    assert _verification_fields(db_session, entry_id) == before


def test_verify_discovery_hides_foreign_and_missing_entries(client, db_session, discovery_catalog):
    headers, entries = discovery_catalog
    foreign_id = entries['foreign'].id
    before = _verification_fields(db_session, foreign_id)
    payload = {'status': 'official_source_verified', 'verification_notes': 'Reviewed official evidence'}
    expected_error = {'code': 'NOT_FOUND', 'message': 'AIDiscoveryEntry not found'}

    for entry_id in (foreign_id, uuid4()):
        response = client.patch(f'{DISCOVERY_URL}/{entry_id}', headers=headers, json=payload)
        assert response.status_code == 404, response.text
        body = response.json()
        assert body['error'] == expected_error
        assert body['request_id']

    assert _verification_fields(db_session, foreign_id) == before
