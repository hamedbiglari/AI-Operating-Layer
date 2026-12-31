from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, LargeBinary, Numeric, String

from app.api.v1.publications import list_publications
from app.models.publication import Publication
from app.schemas.common import PaginationParams, SortParams


def _is_uuid_column(column):
    try:
        if column.type.python_type is UUID:
            return True
    except Exception:
        pass
    return 'uuid' in str(column.type).lower()


def _value_for_column(column):
    type_name = str(column.type).lower()
    name = column.name.lower()
    token = uuid4().hex[:12]

    enums = getattr(column.type, 'enums', None)
    if enums:
        return enums[0]
    if 'array' in type_name:
        return []
    if 'json' in type_name:
        return {}
    if _is_uuid_column(column):
        return uuid4()
    if isinstance(column.type, Boolean):
        return False
    if isinstance(column.type, DateTime):
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if isinstance(column.type, Date):
        return datetime.now(timezone.utc).date()
    if isinstance(column.type, (Integer, Numeric, Float)):
        return 1
    if isinstance(column.type, LargeBinary):
        return b''
    if isinstance(column.type, String):
        if name in {'language', 'locale'}:
            return 'en'
        if name == 'currency':
            return 'USD'
        if name in {'status', 'state'}:
            return 'active'
        if name in {'role', 'user_role'}:
            return 'viewer'
        if name == 'visibility':
            return 'private'
        if name in {'kind', 'type', 'object_type'}:
            return 'document'
        if name == 'email':
            return f'u{token}@example.test'
        if name == 'slug':
            return f's-{token}'
        if name in {'name', 'title', 'label'}:
            return f'{name}-{token}'
        if name in {'code', 'key', 'section_key'}:
            return f'{name}-{token}'
        if name in {'url', 'uri'}:
            return f'https://example.test/{token}'
        return token
    return token


def _insert_row(db_session, table, overrides=None):
    overrides = overrides or {}
    values = {}
    primary_key = list(table.primary_key.columns)[0]

    for column in table.columns:
        if column.name in overrides:
            values[column.name] = overrides[column.name]
            continue

        if column.primary_key:
            if column.autoincrement is True or (
                column.autoincrement == 'auto' and isinstance(column.type, Integer)
            ):
                continue
            values[column.name] = _value_for_column(column)
            continue

        if column.nullable:
            continue
        if column.default is not None or column.server_default is not None:
            continue

        foreign_key = next(iter(column.foreign_keys), None)
        if foreign_key is not None:
            parent_table = foreign_key.column.table
            parent_value = _insert_row(db_session, parent_table)
            values[column.name] = parent_value
            continue

        values[column.name] = _value_for_column(column)

    result = db_session.execute(table.insert().values(**values))
    if primary_key.name in values:
        return values[primary_key.name]
    return result.inserted_primary_key[0]


def _referenced_table(table, column_name):
    for foreign_key in table.foreign_keys:
        if foreign_key.parent.name == column_name:
            return foreign_key.column.table
    raise AssertionError(f'No foreign key found for {column_name}')


def _create_organization(db_session):
    publication_table = Publication.__table__
    organization_table = _referenced_table(publication_table, 'organization_id')
    return _insert_row(db_session, organization_table)


def _create_knowledge_object(db_session, organization_id):
    publication_table = Publication.__table__
    organization_table = _referenced_table(publication_table, 'organization_id')
    knowledge_object_table = _referenced_table(publication_table, 'knowledge_object_id')
    overrides = {}
    for foreign_key in knowledge_object_table.foreign_keys:
        if foreign_key.column.table is organization_table:
            overrides[foreign_key.parent.name] = organization_id
    return _insert_row(db_session, knowledge_object_table, overrides)


def _create_organization_and_knowledge_object(db_session):
    organization_id = _create_organization(db_session)
    knowledge_object_id = _create_knowledge_object(db_session, organization_id)
    return organization_id, knowledge_object_id


def _insert_publication(
    db_session,
    organization_id,
    knowledge_object_id,
    status,
    title,
    publication_version,
    created_at,
):
    overrides = {
        'organization_id': organization_id,
        'knowledge_object_id': knowledge_object_id,
        'status': status,
        'title': title,
        'language': 'en',
        'publication_version': publication_version,
        'created_at': created_at,
    }
    return _insert_row(db_session, Publication.__table__, overrides)


def _call_list(db_session, organization_id, knowledge_object_id=None, status=None):
    return list_publications(
        p=PaginationParams(limit=100, offset=0),
        sort=SortParams(),
        knowledge_object_id=knowledge_object_id,
        status=status,
        user=SimpleNamespace(organization_id=organization_id),
        db=db_session,
    )


def test_list_publications_filters_by_knowledge_object_id(db_session):
    organization_id, target_knowledge_object_id = _create_organization_and_knowledge_object(db_session)
    other_knowledge_object_id = _create_knowledge_object(db_session, organization_id)
    other_organization_id, other_organization_knowledge_object_id = _create_organization_and_knowledge_object(db_session)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    _insert_publication(
        db_session,
        organization_id,
        target_knowledge_object_id,
        'published',
        'target-publication',
        1,
        now,
    )
    _insert_publication(
        db_session,
        organization_id,
        other_knowledge_object_id,
        'published',
        'other-knowledge-object',
        1,
        now,
    )
    _insert_publication(
        db_session,
        other_organization_id,
        other_organization_knowledge_object_id,
        'published',
        'other-organization',
        1,
        now,
    )
    db_session.flush()

    page = _call_list(
        db_session,
        organization_id,
        knowledge_object_id=target_knowledge_object_id,
    )

    assert page.total == 1
    assert [item['title'] for item in page.items] == ['target-publication']


def test_list_publications_filters_by_status_within_organization(db_session):
    organization_id, knowledge_object_id = _create_organization_and_knowledge_object(db_session)
    other_organization_id, other_knowledge_object_id = _create_organization_and_knowledge_object(db_session)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    _insert_publication(
        db_session,
        organization_id,
        knowledge_object_id,
        'published',
        'published-publication',
        1,
        now,
    )
    _insert_publication(
        db_session,
        organization_id,
        knowledge_object_id,
        'draft',
        'draft-publication',
        2,
        now,
    )
    _insert_publication(
        db_session,
        other_organization_id,
        other_knowledge_object_id,
        'published',
        'other-organization-publication',
        1,
        now,
    )
    db_session.flush()

    page = _call_list(db_session, organization_id, status='published')

    assert page.total == 1
    assert [item['title'] for item in page.items] == ['published-publication']


def test_list_publications_combines_knowledge_object_and_status_filters(db_session):
    organization_id, target_knowledge_object_id = _create_organization_and_knowledge_object(db_session)
    other_knowledge_object_id = _create_knowledge_object(db_session, organization_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    _insert_publication(
        db_session,
        organization_id,
        target_knowledge_object_id,
        'published',
        'matching-publication',
        1,
        now,
    )
    _insert_publication(
        db_session,
        organization_id,
        target_knowledge_object_id,
        'draft',
        'wrong-status',
        2,
        now,
    )
    _insert_publication(
        db_session,
        organization_id,
        other_knowledge_object_id,
        'published',
        'wrong-knowledge-object',
        1,
        now,
    )
    db_session.flush()

    page = _call_list(
        db_session,
        organization_id,
        knowledge_object_id=target_knowledge_object_id,
        status='published',
    )

    assert page.total == 1
    assert [item['title'] for item in page.items] == ['matching-publication']
