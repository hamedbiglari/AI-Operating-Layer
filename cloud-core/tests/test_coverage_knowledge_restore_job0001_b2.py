from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.services import knowledge_restore_service as svc


@pytest.fixture
def scope():
    return {
        "organization_id": uuid4(),
        "knowledge_object_id": uuid4(),
        "user_id": uuid4(),
    }


@pytest.mark.parametrize("error", [
    AttributeError, NotImplementedError
])
def test_column_without_python_type(error):
    class CustomType:
        @property
        def python_type(self):
            raise error("Unavailable")

    column = SimpleNamespace(type=CustomType())
    model = SimpleNamespace(
        __table__=SimpleNamespace(columns={"field": column})
    )
    value = object()
    assert svc._column_value(model, "field", value) is value


def test_column_datetime_utc():
    value = svc._column_value(
        svc.Entity, "merged_at", "2026-12-18T12:30:00Z"
    )
    assert value == datetime(
        2026, 12, 18, 12, 30, tzinfo=timezone.utc
    )


@pytest.mark.parametrize("existing", [False, True])
def test_apply_merged_entity(scope, existing):
    db = MagicMock()
    parent_id = uuid4()
    actor = scope["user_id"]
    merged_at = datetime.now(timezone.utc)

    target = {
        "id": str(uuid4()),
        "merged_into_entity_id": str(parent_id),
        "merged_at": merged_at.isoformat(),
        "merged_by_user_id": str(actor),
    }

    row = svc.Entity() if existing else None

    result = svc._apply_row(
        db, kind="entity", target=target,
        row=row, **scope
    )

    assert result.organization_id == scope["organization_id"]
    assert result.knowledge_object_id == scope["knowledge_object_id"]

    if existing:
        assert result is row
        assert result.merged_into_entity_id == parent_id
        assert result.merged_at == merged_at
        assert result.merged_by_user_id == actor
        db.add.assert_not_called()
    else:
        assert result.merged_into_entity_id is None
        assert result.merged_at is None
        assert result.merged_by_user_id is None
        db.add.assert_called_once_with(result)

    db.flush.assert_called_once()
    db.commit.assert_not_called()


def test_restore_graph_without_changes(scope):
    db = MagicMock()
    result = svc._restore_graph(
        db, revisions=[], target_version=0,
        created_at=datetime.now(timezone.utc),
        **scope
    )
    assert result == ([], 0)
    db.flush.assert_not_called()
    db.delete.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize("knowledge,graph", [(0, 0), (1, -1)])
def test_restore_invalid_versions(scope, knowledge, graph):
    db = MagicMock()
    db.scalar.side_effect = [
        SimpleNamespace(version=2), 1
    ]

    with pytest.raises(HTTPException) as exc:
        svc._restore_knowledge_point_impl(
            db, **scope,
            target_knowledge_version=knowledge,
            target_graph_version=graph,
            expected_knowledge_version=2,
            expected_graph_version=1,
        )

    assert exc.value.status_code == 422
    assert "valid range" in exc.value.detail
    db.commit.assert_not_called()


def test_restore_missing_metadata(scope):
    db = MagicMock()
    db.scalar.side_effect = [
        SimpleNamespace(version=2), 1, None
    ]

    with pytest.raises(HTTPException) as exc:
        svc._restore_knowledge_point_impl(
            db, **scope,
            target_knowledge_version=1,
            target_graph_version=1,
            expected_knowledge_version=2,
            expected_graph_version=1,
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Knowledge version not found"
    db.commit.assert_not_called()


def test_restore_missing_graph_revision(scope):
    db = MagicMock()
    metadata = SimpleNamespace(
        snapshot={"category_id": None, "snapshot_schema": 2},
        created_at=datetime.now(timezone.utc),
    )

    db.scalar.side_effect = [
        SimpleNamespace(version=2), 2, metadata
    ]
    db.scalars.return_value.all.return_value = [
        SimpleNamespace(version=2)
    ]

    with pytest.raises(HTTPException) as exc:
        svc._restore_knowledge_point_impl(
            db, **scope,
            target_knowledge_version=1,
            target_graph_version=1,
            expected_knowledge_version=2,
            expected_graph_version=2,
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Graph version not found"
    db.commit.assert_not_called()


@pytest.mark.parametrize("category_exists", [False, True])
def test_restore_category_and_transaction(
    scope, monkeypatch, category_exists
):
    db = MagicMock()
    now = datetime.now(timezone.utc)
    category_id = uuid4()
    snapshot = {
        "snapshot_schema": 2,
        "category_id": str(category_id),
        "canonical_name": "Historical knowledge",
        "slug": "historical-knowledge",
        "status": None,
    }

    obj = SimpleNamespace(version=2)
    metadata = SimpleNamespace(
        snapshot=snapshot, created_at=now
    )

    db.scalar.side_effect = [
        obj, 0, metadata, 1,
        object() if category_exists else None,
    ]
    db.scalars.return_value.all.return_value = []

    serialize = MagicMock(return_value={"unchanged": True})
    restore_graph = MagicMock(return_value=([], 0))
    audit = MagicMock()

    monkeypatch.setattr(
        svc.knowledge_service, "_serialize_snapshot", serialize
    )
    monkeypatch.setattr(svc, "_restore_graph", restore_graph)
    monkeypatch.setattr(svc, "record_audit_log", audit)

    db.commit.side_effect = IntegrityError(
        "commit", {}, Exception("constraint conflict")
    )

    with pytest.raises(HTTPException) as exc:
        svc._restore_knowledge_point_impl(
            db, **scope,
            target_knowledge_version=1,
            target_graph_version=0,
            expected_knowledge_version=2,
            expected_graph_version=0,
        )

    assert exc.value.status_code == 409

    if category_exists:
        assert "no changes were saved" in exc.value.detail
        assert obj.category_id == category_id
        restore_graph.assert_called_once()
        audit.assert_called_once()
        db.commit.assert_called_once()
        db.rollback.assert_called_once()
        db.refresh.assert_not_called()
    else:
        assert "category is no longer available" in exc.value.detail
        restore_graph.assert_not_called()
        audit.assert_not_called()
        db.commit.assert_not_called()