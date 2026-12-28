import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import Enum as SAEnum, select

from app.models.source import Source
from app.services import federated_research_service as svc


def _python_type(column):
    try:
        return column.type.python_type
    except (AttributeError, NotImplementedError):
        return str


def _value_for_column(column, suffix):
    name = column.name.lower()
    if isinstance(column.type, SAEnum) and column.type.enums:
        return column.type.enums[0]
    if name == "id":
        return uuid.uuid4()
    if "slug" in name:
        return f"access-state-{suffix}"
    if "email" in name:
        return f"access-{suffix}@example.test"
    if "title" in name or name in {"name", "canonical_title", "display_name"}:
        return f"Access state regression {suffix}"
    if "url" in name or "uri" in name:
        return "https://example.test/source"
    if name in {"source_type", "type", "kind"}:
        return "article"
    if name == "provider":
        return "test"
    if name == "content_access":
        return "metadata_only"
    if name == "full_text_accessed":
        return False
    if name.endswith("_origin") or "origin" in name:
        return "uploaded"
    if name.endswith("_at") or "date" in name or "time" in name:
        return datetime.now(timezone.utc)
    if name.endswith("_id"):
        return uuid.uuid4()
    python_type = _python_type(column)
    if python_type is bool:
        return "active" in name or "enabled" in name
    if python_type is int:
        return 0
    if python_type is float:
        return 0.0
    if python_type is uuid.UUID:
        return uuid.uuid4()
    if python_type is datetime:
        return datetime.now(timezone.utc)
    if python_type is dict:
        return {}
    if python_type is list:
        return []
    return f"test-{suffix}"


def _create_row(db_session, table, overrides=None, _cache=None, _depth=0):
    overrides = dict(overrides or {})
    cache = {} if _cache is None else _cache
    key = table.name
    if key in cache:
        return cache[key]
    if _depth > 4:
        return None

    values = {}
    suffix = uuid.uuid4().hex
    for column in table.columns:
        name = column.name
        if name in overrides:
            values[name] = overrides[name]
            continue

        python_type = _python_type(column)
        if column.primary_key:
            if python_type is int:
                continue
            values[name] = _value_for_column(column, suffix)
            continue
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        if column.foreign_keys:
            target_column = next(iter(column.foreign_keys)).column
            target_table = target_column.table
            if target_table is table:
                values[name] = None
            else:
                values[name] = _create_row(
                    db_session,
                    target_table,
                    _cache=cache,
                    _depth=_depth + 1,
                )
            continue
        values[name] = _value_for_column(column, suffix)

    result = db_session.execute(table.insert().values(**values))
    primary_keys = [column for column in table.columns if column.primary_key]
    if primary_keys:
        pk_name = primary_keys[0].name
        if pk_name in values:
            row_id = values[pk_name]
        else:
            inserted = result.inserted_primary_key
            row_id = inserted[0] if inserted else None
    else:
        row_id = None
    cache[key] = row_id
    db_session.flush()
    return row_id


def _organization_table():
    foreign_keys = list(Source.__table__.c.organization_id.foreign_keys)
    if not foreign_keys:
        return None
    return next(iter(foreign_keys)).column.table


def _organization_id(db_session):
    table = _organization_table()
    if table is None:
        return uuid.uuid4()
    row = db_session.execute(select(table).limit(1)).first()
    if row is not None:
        value = getattr(row, "id", None)
        return value if value is not None else row[0]
    return _create_row(db_session, table)


def _new_source(db_session, organization_id, **overrides):
    table = Source.__table__
    cache = {}
    org_table = _organization_table()
    if org_table is not None:
        cache[org_table.name] = organization_id

    values = {
        "organization_id": organization_id,
        "content_access": "metadata_only",
        "full_text_accessed": False,
    }
    values.update(overrides)
    values = {key: value for key, value in values.items() if key in table.c}

    source_id = _create_row(db_session, table, overrides=values, _cache=cache)
    source = db_session.get(Source, source_id)
    assert source is not None
    return source


def test_set_access_state_missing_source_returns_404(db_session):
    organization_id = _organization_id(db_session)

    with pytest.raises(HTTPException) as exc_info:
        svc.set_access_state(
            db_session,
            organization_id=organization_id,
            source_id=uuid.uuid4(),
            state="abstract_only",
            reason=None,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Source not found."


def test_set_access_state_rejects_weaker_state_when_full_text_accessed(db_session):
    organization_id = _organization_id(db_session)
    overrides = {
        "content_access": "full_text_available",
        "full_text_accessed": True,
    }
    if "full_text_origin" in Source.__table__.c:
        overrides["full_text_origin"] = "user_upload"
    source = _new_source(db_session, organization_id, **overrides)
    before = (source.content_access, source.full_text_accessed)

    with pytest.raises(HTTPException) as exc_info:
        svc.set_access_state(
            db_session,
            organization_id=organization_id,
            source_id=source.id,
            state="abstract_only",
            reason="Publisher paywall",
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "This source already has full text; a weaker state cannot be recorded."
    db_session.refresh(source)
    assert (source.content_access, source.full_text_accessed) == before


def test_set_access_state_updates_source_and_returns_recorded_state(db_session):
    organization_id = _organization_id(db_session)
    source = _new_source(db_session, organization_id)

    result = svc.set_access_state(
        db_session,
        organization_id=organization_id,
        source_id=source.id,
        state="paywalled",
        reason="Publisher paywall",
    )

    assert result["source_id"] == str(source.id)
    assert result["content_access"] == "paywalled"
    assert result["reason"] == "Publisher paywall"
    assert result["checked_at"] is not None

    db_session.refresh(source)
    assert source.content_access == "paywalled"
    assert source.access_blocked_reason == "Publisher paywall"
    assert source.access_checked_at is not None
    assert source.full_text_accessed is False


def test_set_access_state_rejects_unknown_state_before_lookup(db_session):
    organization_id = _organization_id(db_session)

    with pytest.raises(HTTPException) as exc_info:
        svc.set_access_state(
            db_session,
            organization_id=organization_id,
            source_id=uuid.uuid4(),
            state="full_text_available",
            reason=None,
        )

    assert exc_info.value.status_code == 422
    assert "state must be one of" in exc_info.value.detail
