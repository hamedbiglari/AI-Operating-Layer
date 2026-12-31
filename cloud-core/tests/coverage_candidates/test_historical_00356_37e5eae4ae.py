"""Database regressions for workspace scope reference validation."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_schema import Category
from app.models.organization import Organization
from app.services.workspace_service import _check_scope_refs


@pytest.fixture
def scope_references(db_session):
    references = {}
    for tenant in ('local', 'foreign'):
        organization = Organization(name=f'Scope test {tenant}', slug=uuid4().hex)
        db_session.add(organization)
        db_session.flush()

        knowledge_object = KnowledgeObject(
            organization_id=organization.id,
            canonical_name='Scope test topic',
            slug='scope-test-topic',
            object_type='topic',
        )
        category = Category(
            organization_id=organization.id,
            name='Scope test category',
            slug='scope-test-category',
        )
        db_session.add_all([knowledge_object, category])
        db_session.flush()
        references[tenant] = (
            organization.id,
            {'knowledge_object_id': knowledge_object.id, 'category_id': category.id},
        )
    return references


@pytest.mark.parametrize(
    ('reference', 'detail'),
    [
        ('knowledge_object_id', 'Knowledge object not found.'),
        ('category_id', 'Category not found.'),
    ],
)
@pytest.mark.parametrize('invalid_source', ['missing', 'foreign'])
def test_scope_rejects_missing_or_foreign_reference(
    db_session, scope_references, reference, detail, invalid_source
):
    organization_id, local_scope = scope_references['local']
    scope = local_scope.copy()
    if invalid_source == 'foreign':
        _, foreign_scope = scope_references['foreign']
        scope[reference] = foreign_scope[reference]
    else:
        scope[reference] = uuid4()

    with pytest.raises(HTTPException) as exc_info:
        _check_scope_refs(db_session, organization_id, **scope)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == detail


@pytest.mark.parametrize(
    'omitted',
    [(), ('knowledge_object_id',), ('category_id',), ('knowledge_object_id', 'category_id')],
    ids=['both-present', 'category-only', 'knowledge-object-only', 'both-omitted'],
)
def test_scope_accepts_local_and_optional_references(db_session, scope_references, omitted):
    organization_id, local_scope = scope_references['local']
    scope = {name: None if name in omitted else value for name, value in local_scope.items()}

    assert _check_scope_refs(db_session, organization_id, **scope) is None
