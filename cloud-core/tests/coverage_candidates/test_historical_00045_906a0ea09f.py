"""Database regressions for the source detail research-projects endpoint."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.models.document import Document
from app.models.enums import ResearchMode, ResearchReferenceType, UserRole
from app.models.evidence import Evidence
from app.models.organization import Organization
from app.models.research_project import ResearchProject
from app.models.research_task import ResearchTask
from app.models.research_task_reference import ResearchTaskReference
from app.models.source import Source
from app.models.user import User
from tests.conftest import bearer_header


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Shadow the Redis-backed fixture for these authenticated GET requests."""
    monkeypatch.setattr('app.security.rate_limit._redis_client', lambda: None)


@pytest.fixture
def source_access(db_session):
    tenant, foreign_tenant = [
        Organization(name=name, slug=f'source-regression-{uuid4().hex}')
        for name in ('Source tenant', 'Other tenant')
    ]
    db_session.add_all([tenant, foreign_tenant])
    db_session.flush()

    owner, colleague, outsider = [
        User(
            organization_id=organization.id,
            name=name,
            email=f'{uuid4().hex}@example.test',
            role=UserRole.VIEWER,
        )
        for name, organization in (
            ('Source owner', tenant),
            ('Same-tenant colleague', tenant),
            ('Other-tenant reader', foreign_tenant),
        )
    ]
    db_session.add_all([owner, colleague, outsider])
    db_session.flush()

    source = Source(
        organization_id=tenant.id,
        owner_user_id=owner.id,
        source_type='scientific_paper',
        title='Target source',
    )
    db_session.add(source)
    db_session.flush()
    return source, owner, colleague, outsider


def _get_tab(client, user, source_id, tab='research-projects', **params):
    return client.get(
        f'/api/v1/sources/{source_id}/{tab}',
        headers=bearer_header(
            user_id=str(user.id),
            organization_id=str(user.organization_id),
            role=user.role.value,
        ),
        params=params,
    )


def _project(db_session, organization_id, name, updated_at, references, *, private_owner=None):
    project = ResearchProject(
        organization_id=organization_id,
        name=name,
        objective=f'Investigate {name}',
        mode=ResearchMode.USER_DRIVEN,
        privacy_state='private' if private_owner else 'shared',
        owner_user_id=private_owner,
        updated_at=updated_at,
    )
    task = ResearchTask(organization_id=organization_id, task_type='search', query=name)
    project.tasks.append(task)
    task.references.extend(
        ResearchTaskReference(
            organization_id=organization_id,
            reference_type=reference_type,
            reference_id=reference_id,
        )
        for reference_type, reference_id in references
    )
    db_session.add(project)
    return project


@pytest.mark.parametrize('tab', ['research-projects', 'knowledge-gaps', 'history'])
def test_source_tabs_require_an_owned_source(client, source_access, tab):
    source, owner, colleague, outsider = source_access
    for reader, source_id in ((owner, uuid4()), (colleague, source.id), (outsider, source.id)):
        response = _get_tab(client, reader, source_id, tab)
        assert response.status_code == 404, response.text
        assert response.json()['error'] == {'code': 'NOT_FOUND', 'message': 'Source not found'}


@pytest.mark.parametrize('tab', ['research-projects', 'knowledge-gaps'])
def test_source_tabs_empty_page_and_pagination_bounds(client, source_access, tab):
    source, owner, _, _ = source_access
    for params, limit, offset in (({}, 50, 0), ({'limit': 200, 'offset': 4}, 200, 4)):
        response = _get_tab(client, owner, source.id, tab, **params)
        assert response.status_code == 200, response.text
        assert response.json() == {'items': [], 'total': 0, 'limit': limit, 'offset': offset}

    for field, value in (('limit', 0), ('limit', 201), ('offset', -1)):
        response = _get_tab(client, owner, source.id, tab, **{field: value})
        assert response.status_code == 422, response.text
        body = response.json()
        assert body['error']['code'] == 'VALIDATION_ERROR'
        assert any(detail['loc'] == ['query', field] for detail in body['details'])


def test_research_projects_follow_source_provenance_and_paginate_distinct_visible_projects(
    client, db_session, source_access
):
    source, owner, colleague, outsider = source_access
    org_id = source.organization_id
    other_source = Source(
        organization_id=org_id, owner_user_id=owner.id, source_type='website', title='Unrelated source'
    )
    db_session.add(other_source)
    db_session.flush()
    document = Document(organization_id=org_id, source_id=source.id, title='Target document')
    evidence = Evidence(organization_id=org_id, source_id=source.id, summary='Target evidence')
    unrelated_document = Document(
        organization_id=org_id, source_id=other_source.id, title='Unrelated document'
    )
    db_session.add_all([document, evidence, unrelated_document])
    db_session.flush()

    source_ref = (ResearchReferenceType.SOURCE, source.id)
    document_ref = (ResearchReferenceType.DOCUMENT, document.id)
    evidence_ref = (ResearchReferenceType.EVIDENCE, evidence.id)
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    middle = old + timedelta(days=1)
    recent = middle + timedelta(days=1)

    direct = _project(db_session, org_id, 'Direct source', recent, [source_ref])
    via_document = _project(db_session, org_id, 'Derived document', middle, [document_ref])
    via_evidence = _project(
        db_session, org_id, 'Owner-private evidence project', old, [evidence_ref], private_owner=owner.id
    )
    _project(db_session, org_id, 'Multiple matching references', middle, [source_ref, document_ref, evidence_ref])
    _project(db_session, org_id, 'Colleague-private project', recent, [source_ref], private_owner=colleague.id)
    _project(db_session, outsider.organization_id, 'Foreign project', recent, [source_ref])
    _project(
        db_session,
        org_id,
        'Unrelated provenance',
        recent,
        [(ResearchReferenceType.SOURCE, other_source.id), (ResearchReferenceType.DOCUMENT, unrelated_document.id)],
    )
    _project(db_session, org_id, 'Wrong reference type', recent, [(ResearchReferenceType.DOCUMENT, source.id)])
    multiple = next(project for project in db_session.new if isinstance(project, ResearchProject) and project.name == 'Multiple matching references')
    db_session.flush()

    tied = sorted([via_document, multiple], key=lambda project: project.id)
    expected = [direct, *tied, via_evidence]
    for offset, projects in ((0, expected[:2]), (2, expected[2:]), (4, [])):
        response = _get_tab(client, owner, source.id, limit=2, offset=offset)
        assert response.status_code == 200, response.text
        page = response.json()
        assert (page['total'], page['limit'], page['offset']) == (4, 2, offset)
        assert [item['id'] for item in page['items']] == [str(project.id) for project in projects]
        for item, project in zip(page['items'], projects):
            assert item['organization_id'] == str(org_id)
            assert item['name'] == project.name
            assert item['objective'] == project.objective
            assert item['mode'] == 'user_driven'
            assert item['status'] == 'draft'
            assert datetime.fromisoformat(item['updated_at'].replace('Z', '+00:00')) == project.updated_at
