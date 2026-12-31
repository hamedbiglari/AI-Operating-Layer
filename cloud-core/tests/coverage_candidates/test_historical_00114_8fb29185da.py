"""Database-backed regression tests for source history and sibling tabs."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.enums import UserRole
from app.models.organization import Organization
from app.models.source import Source
from app.models.user import User
from app.security.tokens import create_access_token


SOURCE_TABS = ('research-projects', 'knowledge-gaps', 'history')


@pytest.fixture
def make_user(db_session):
    def create(*, name, organization_id=None):
        if organization_id is None:
            organization = Organization(name='Source history tests', slug=f'history-{uuid4().hex}')
            db_session.add(organization)
            db_session.flush()
            organization_id = organization.id
        user = User(
            organization_id=organization_id,
            email=f'{uuid4().hex}@example.test',
            name=name,
            role=UserRole.OWNER,
        )
        db_session.add(user)
        db_session.flush()
        return user

    return create


@pytest.fixture
def make_source(db_session):
    def create(owner, title='Owned source'):
        source = Source(
            organization_id=owner.organization_id,
            owner_user_id=owner.id,
            source_type='website',
            title=title,
        )
        db_session.add(source)
        db_session.flush()
        return source

    return create


@pytest.fixture
def owner_and_source(make_user, make_source):
    owner = make_user(name='Source Owner')
    return owner, make_source(owner)


def _headers(user):
    token = create_access_token(
        user_id=str(user.id),
        organization_id=str(user.organization_id),
        role=user.role.value,
        auth_version=user.auth_version,
    )
    return {'Authorization': f'Bearer {token}'}


def _tab_url(source_id, tab):
    return f'{settings.API_V1_PREFIX}/sources/{source_id}/{tab}'


@pytest.mark.parametrize('tab', SOURCE_TABS)
def test_source_tabs_require_an_owned_source(client, owner_and_source, make_user, tab):
    owner, source = owner_and_source
    colleague = make_user(name='Same organization', organization_id=owner.organization_id)
    outsider = make_user(name='Different organization')

    for requester, source_id in ((owner, uuid4()), (colleague, source.id), (outsider, source.id)):
        response = client.get(_tab_url(source_id, tab), headers=_headers(requester))
        assert response.status_code == 404, response.text
        assert response.json()['error'] == {'code': 'NOT_FOUND', 'message': 'Source not found'}


@pytest.mark.parametrize('tab', SOURCE_TABS)
def test_source_tabs_empty_page_and_pagination_bounds(client, owner_and_source, tab):
    owner, source = owner_and_source
    url = _tab_url(source.id, tab)
    headers = _headers(owner)

    for params, limit, offset in (({}, 50, 0), ({'limit': 200, 'offset': 7}, 200, 7)):
        response = client.get(url, headers=headers, params=params)
        assert response.status_code == 200, response.text
        assert response.json() == {'items': [], 'total': 0, 'limit': limit, 'offset': offset}

    for field, value in (('limit', 0), ('limit', 201), ('offset', -1)):
        response = client.get(url, headers=headers, params={field: value})
        assert response.status_code == 422, response.text
        body = response.json()
        assert body['error']['code'] == 'VALIDATION_ERROR'
        assert [error['loc'] for error in body['details']] == [['query', field]]


def test_source_history_filters_and_paginates_audit_events(
    client, db_session, owner_and_source, make_user, make_source
):
    owner, source = owner_and_source
    outsider = make_user(name='Other tenant')
    other_source = make_source(owner, title='Unrelated source')
    document = Document(organization_id=owner.organization_id, source_id=source.id, title='Ingested')
    unrelated_document = Document(
        organization_id=owner.organization_id, source_id=other_source.id, title='Unrelated'
    )
    db_session.add_all([document, unrelated_document])
    db_session.flush()

    timestamp = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
    lower_id, higher_id = sorted((uuid4(), uuid4()))
    source_event = AuditLog(
        id=lower_id,
        organization_id=owner.organization_id,
        user_id=owner.id,
        action='source.updated',
        resource_type='source',
        resource_id=source.id,
        created_at=timestamp,
        old_value={'title': 'Before'},
        new_value={'title': source.title},
    )
    document_event = AuditLog(
        id=higher_id,
        organization_id=owner.organization_id,
        action='document.ingested',
        resource_type='document',
        resource_id=document.id,
        created_at=timestamp,
        new_value={'status': 'extracted'},
    )
    older_event = AuditLog(
        organization_id=owner.organization_id,
        user_id=owner.id,
        action='source.created',
        resource_type='source',
        resource_id=source.id,
        created_at=timestamp - timedelta(days=1),
        new_value={'title': 'Before'},
    )
    db_session.add_all([source_event, document_event, older_event])
    for organization_id, resource_type, resource_id in (
        (owner.organization_id, 'source', other_source.id),
        (owner.organization_id, 'document', unrelated_document.id),
        (owner.organization_id, 'document', source.id),
        (owner.organization_id, 'source', document.id),
        (outsider.organization_id, 'source', source.id),
        (outsider.organization_id, 'document', document.id),
    ):
        db_session.add(AuditLog(
            organization_id=organization_id,
            action='unrelated.event',
            resource_type=resource_type,
            resource_id=resource_id,
            created_at=timestamp + timedelta(days=1),
        ))
    db_session.flush()

    url = _tab_url(source.id, 'history')
    headers = _headers(owner)
    for offset, expected_events in (
        (0, [(document_event, None), (source_event, owner)]),
        (2, [(older_event, owner)]),
        (3, []),
    ):
        response = client.get(url, headers=headers, params={'limit': 2, 'offset': offset})
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body['total'], body['limit'], body['offset']) == (3, 2, offset)
        assert len(body['items']) == len(expected_events)
        for item, (event, actor) in zip(body['items'], expected_events):
            assert datetime.fromisoformat(item['created_at'].replace('Z', '+00:00')) == event.created_at
            assert {key: value for key, value in item.items() if key != 'created_at'} == {
                'id': str(event.id),
                'action': event.action,
                'resource_type': event.resource_type,
                'resource_id': str(event.resource_id),
                'actor_user_id': str(actor.id) if actor is not None else None,
                'actor_name': actor.name if actor is not None else None,
                'old_value': event.old_value,
                'new_value': event.new_value,
            }
