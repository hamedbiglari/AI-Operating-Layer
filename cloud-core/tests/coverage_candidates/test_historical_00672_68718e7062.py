'''Regression tests for platform-admin organization listing filters.'''
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.organization import Organization
from app.models.platform_admin import PlatformAdmin

A = '/api/v1/admin'
PASSWORD = 'member-pass-12345'


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account['user']['id']),
        organization_id=uuid.UUID(account['organization']['id']),
    ))
    db.flush()


def _organization(db, account):
    org_id = uuid.UUID(account['organization']['id'])
    return db.execute(select(Organization).where(Organization.id == org_id)).scalar_one()


def _add_member(client, headers, name):
    response = client.post('/api/v1/users', headers=headers, json={
        'email': f'{name.lower()}-{uuid.uuid4().hex[:8]}@example.com',
        'name': name,
        'password': PASSWORD,
        'role': 'editor',
    })
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_list_organizations_filters_by_trimmed_slug_and_reports_user_count(
    client, db_session, register_org,
):
    admin = register_org()
    matching = register_org()
    other = register_org()
    _grant(db_session, admin)

    matching_org = _organization(db_session, matching)
    other_org = _organization(db_session, other)
    matching_org.slug = f'regression-{uuid.uuid4().hex[:12]}'
    other_org.slug = f'other-{uuid.uuid4().hex[:12]}'
    db_session.flush()

    slug = matching_org.slug
    matching_id = str(matching_org.id)
    other_id = str(other_org.id)
    _add_member(client, matching['headers'], 'Nora')

    response = client.get(
        f'{A}/organizations',
        headers=admin['headers'],
        params={'q': f'  {slug}  '},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['total'] == 1
    assert [item['id'] for item in body['items']] == [matching_id]
    assert body['items'][0]['user_count'] == 2
    assert other_id not in [item['id'] for item in body['items']]


def test_list_organizations_filters_by_name_case_insensitively(
    client, db_session, register_org,
):
    admin = register_org()
    matching = register_org()
    other = register_org()
    _grant(db_session, admin)

    matching_org = _organization(db_session, matching)
    other_org = _organization(db_session, other)
    matching_org.name = f'Regression Organization {uuid.uuid4().hex[:12]}'
    other_org.name = f'Other Organization {uuid.uuid4().hex[:12]}'
    db_session.flush()

    name = matching_org.name
    matching_id = str(matching_org.id)
    other_id = str(other_org.id)

    response = client.get(
        f'{A}/organizations',
        headers=admin['headers'],
        params={'q': name.upper()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['total'] == 1
    assert [item['id'] for item in body['items']] == [matching_id]
    assert other_id not in [item['id'] for item in body['items']]


def test_list_organizations_whitespace_query_returns_unfiltered_page(
    client, db_session, register_org,
):
    admin = register_org()
    first = register_org()
    second = register_org()
    _grant(db_session, admin)

    first_id = str(_organization(db_session, first).id)
    second_id = str(_organization(db_session, second).id)

    response = client.get(
        f'{A}/organizations',
        headers=admin['headers'],
        params={'q': '   ', 'limit': 100},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    ids = {item['id'] for item in body['items']}
    assert first_id in ids
    assert second_id in ids
    assert body['total'] >= 3
    assert body['total'] >= len(body['items'])
