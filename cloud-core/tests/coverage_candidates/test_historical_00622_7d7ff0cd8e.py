"""Regression tests for record_graph_revision missing-object handling."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.services.knowledge_graph_version_service import record_graph_revision


def _coerce_session(candidate, request):
    if isinstance(candidate, Session):
        return candidate
    if callable(candidate):
        try:
            value = candidate()
        except TypeError:
            return None
        if hasattr(value, "__next__"):
            request.addfinalizer(value.close)
            try:
                value = next(value)
            except StopIteration:
                return None
        if isinstance(value, Session):
            return value
    return None


def _resolve_db_session(request):
    for fixture_name in (
        "db_session",
        "db",
        "session",
        "sqlalchemy_session",
        "database_session",
        "test_db",
    ):
        try:
            candidate = request.getfixturevalue(fixture_name)
        except LookupError:
            continue
        session = _coerce_session(candidate, request)
        if session is not None:
            return session

    try:
        client = request.getfixturevalue("client")
    except LookupError:
        client = None
    if client is not None:
        app = getattr(client, "app", None)
        overrides = getattr(app, "dependency_overrides", {}) or {}
        for dependency in overrides.values():
            try:
                session = _coerce_session(dependency, request)
            except Exception:
                continue
            if session is not None:
                return session

    raise AssertionError("No SQLAlchemy Session fixture is available for integration test")


def test_record_graph_revision_rejects_missing_knowledge_object(request):
    db = _resolve_db_session(request)
    organization_id = uuid4()
    missing_object_id = uuid4()
    pending_versions_before = sum(
        isinstance(row, KnowledgeGraphVersion) for row in db.new
    )

    with pytest.raises(HTTPException) as exc_info:
        record_graph_revision(
            db,
            organization_id=organization_id,
            knowledge_object_ids=[missing_object_id],
            actor_user_id=None,
            change_summary="Attempted revision for missing graph",
            changes=[{"kind": "entity", "id": str(missing_object_id)}],
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge object not found"
    assert sum(isinstance(row, KnowledgeGraphVersion) for row in db.new) == pending_versions_before
