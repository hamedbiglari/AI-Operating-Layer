import uuid
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, status

from app.models.enums import MappedObjectType
from app.models.wordpress_mapping import WordPressMapping
from app.services.wordpress_mapping_service import get_mapping_or_404

try:
    from _pytest.fixtures import FixtureLookupError
except Exception:
    class FixtureLookupError(Exception):
        pass


def _resolve_fixture(request, names):
    for name in names:
        try:
            return request.getfixturevalue(name)
        except FixtureLookupError:
            continue
    return None


def _get_db_session(request):
    db = _resolve_fixture(
        request,
        ('db_session', 'db', 'session', 'database_session', 'sqlalchemy_session'),
    )
    if db is None:
        pytest.fail('No database session fixture available')
    return db


def _find_model_by_table(model, table_name):
    registry = model.__mapper__.registry
    for mapper in registry.mappers:
        cls = mapper.class_
        if getattr(cls, '__tablename__', None) == table_name:
            return cls
    return None


def _primary_key_name(model):
    return list(model.__table__.primary_key.columns)[0].name


def _value_for_column(column):
    enum_cls = getattr(column.type, 'enum_class', None)
    if enum_cls is not None:
        try:
            return next(iter(enum_cls))
        except StopIteration:
            pass

    try:
        py_type = column.type.python_type
    except (AttributeError, NotImplementedError):
        py_type = str

    name = column.name.lower()
    if py_type is UUID:
        return uuid4()
    if py_type is bool:
        return True
    if py_type is int:
        return uuid4().int % 1_000_000_000
    if py_type is float:
        return 1.0
    if py_type is datetime:
        now = datetime.now(timezone.utc)
        if not getattr(column.type, 'timezone', False):
            now = now.replace(tzinfo=None)
        return now
    if py_type is date:
        return date.today()
    if py_type is bytes:
        return b'test'
    if py_type is str:
        if 'url' in name or 'uri' in name:
            return f'https://example.test/{uuid4().hex[:8]}'
        return f'test-{uuid4().hex[:8]}'
    return f'test-{uuid4().hex[:8]}'


def _create_row(db, model, overrides=None, _seen=None):
    overrides = dict(overrides or {})
    seen = set(_seen or ())
    table = model.__table__
    kwargs = {}

    for column in table.columns:
        if column.name in overrides:
            kwargs[column.name] = overrides[column.name]
            continue

        if column.primary_key and column.default is None and column.server_default is None:
            kwargs[column.name] = _value_for_column(column)
            continue

        if (
            column.primary_key
            or column.nullable
            or column.default is not None
            or column.server_default is not None
        ):
            continue

        foreign_keys = list(column.foreign_keys)
        if foreign_keys:
            target_table = foreign_keys[0].column.table.name
            target_model = _find_model_by_table(model, target_table)
            if target_model is not None and target_table not in seen:
                target_overrides = {}
                target_columns = {col.name for col in target_model.__table__.columns}
                if 'organization_id' in overrides and 'organization_id' in target_columns:
                    target_overrides['organization_id'] = overrides['organization_id']

                target = _create_row(
                    db,
                    target_model,
                    target_overrides,
                    seen | {table.name},
                )
                kwargs[column.name] = getattr(target, _primary_key_name(target_model))
                continue

        kwargs[column.name] = _value_for_column(column)

    instance = model(**kwargs)
    db.add(instance)
    db.flush()
    return instance


def _get_organization_id(request, db):
    organization_model = (
        _find_model_by_table(WordPressMapping, 'organizations')
        or _find_model_by_table(WordPressMapping, 'organization')
    )

    organization = _resolve_fixture(request, ('organization', 'org', 'tenant'))
    organization_id = None
    if organization is not None:
        if isinstance(organization, dict):
            organization_id = organization.get('id')
        elif hasattr(organization, 'id'):
            organization_id = organization.id
        elif isinstance(organization, (UUID, str)):
            organization_id = organization

    if organization_id is not None:
        if organization_model is None:
            return organization_id
        try:
            if db.get(organization_model, organization_id) is not None:
                return organization_id
        except Exception:
            pass

    if organization_model is not None:
        return _create_row(db, organization_model).id

    return organization_id if organization_id is not None else uuid4()


def _create_mapping(db, organization_id):
    return _create_row(
        db,
        WordPressMapping,
        overrides={
            'organization_id': organization_id,
            'object_type': MappedObjectType.PRODUCT,
            'object_id': uuid4(),
        },
    )


def test_get_mapping_or_404_returns_mapping_for_same_organization(request):
    db = _get_db_session(request)
    organization_id = _get_organization_id(request, db)
    mapping = _create_mapping(db, organization_id)

    result = get_mapping_or_404(
        db,
        mapping_id=mapping.id,
        organization_id=organization_id,
    )

    assert result.id == mapping.id
    assert result.organization_id == organization_id


def test_get_mapping_or_404_hides_mapping_from_other_organization(request):
    db = _get_db_session(request)
    organization_id = _get_organization_id(request, db)
    mapping = _create_mapping(db, organization_id)
    other_organization_id = uuid4()

    with pytest.raises(HTTPException) as exc_info:
        get_mapping_or_404(
            db,
            mapping_id=mapping.id,
            organization_id=other_organization_id,
        )

    assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
    assert exc_info.value.detail == 'Mapping not found'


def test_get_mapping_or_404_returns_404_for_missing_mapping(request):
    db = _get_db_session(request)
    organization_id = _get_organization_id(request, db)

    with pytest.raises(HTTPException) as exc_info:
        get_mapping_or_404(
            db,
            mapping_id=uuid4(),
            organization_id=organization_id,
        )

    assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
    assert exc_info.value.detail == 'Mapping not found'
