from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import knowledge_restore_service as svc


@pytest.mark.parametrize("scenario", [
    "restore_merge",
    "missing_entity",
    "unchanged_snapshot",
])
def test_restore_graph_merge_and_history(monkeypatch, scenario):
    db = MagicMock()

    organization_id = uuid4()
    knowledge_object_id = uuid4()
    user_id = uuid4()
    entity_id = uuid4()
    parent_id = uuid4()

    now = datetime.now(timezone.utc)

    row = svc.Entity(
        id=entity_id,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
    )

    before = {
        "id": str(entity_id),
        "merged_into_entity_id": None,
        "merged_at": None,
        "merged_by_user_id": None,
    }

    target = {
        **before,
        "merged_into_entity_id": str(parent_id),
        "merged_at": now.isoformat(),
        "merged_by_user_id": str(user_id),
    }

    revisions = []

    state = MagicMock(return_value={
        ("entity", str(entity_id)): target,
    })

    scoped = MagicMock(return_value=row)
    shared = MagicMock()
    complete = MagicMock()
    apply = MagicMock(return_value=row)

    def snapshot(db_arg, *, kind, row):
        assert kind == "entity"

        if scenario == "unchanged_snapshot":
            return before.copy()

        return {
            "id": str(row.id),
            "merged_into_entity_id": (
                str(row.merged_into_entity_id)
                if row.merged_into_entity_id else None
            ),
            "merged_at": (
                row.merged_at.isoformat()
                if row.merged_at else None
            ),
            "merged_by_user_id": (
                str(row.merged_by_user_id)
                if row.merged_by_user_id else None
            ),
        }

    monkeypatch.setattr(svc, "_target_graph_state", state)
    monkeypatch.setattr(svc, "_get_scoped_row", scoped)
    monkeypatch.setattr(svc, "_assert_not_shared", shared)
    monkeypatch.setattr(svc, "_ensure_complete_snapshot", complete)
    monkeypatch.setattr(svc, "_apply_row", apply)
    monkeypatch.setattr(svc, "_current_snapshot", snapshot)

    record = MagicMock(
        return_value=(
            [] if scenario == "unchanged_snapshot"
            else [SimpleNamespace(version=3)]
        )
    )

    monkeypatch.setattr(
        svc.graph_history,
        "record_graph_revision",
        record,
    )

    db.scalar.return_value = (
        None if scenario == "missing_entity" else row
    )

    args = {
        "revisions": revisions,
        "target_version": 1,
        "organization_id": organization_id,
        "knowledge_object_id": knowledge_object_id,
        "user_id": user_id,
        "created_at": now,
    }

    if scenario == "missing_entity":
        with pytest.raises(HTTPException) as exc:
            svc._restore_graph(db, **args)

        assert exc.value.status_code == 409
        assert exc.value.detail == (
            "A historical merged entity is no longer available."
        )

        record.assert_not_called()
        assert row.merged_into_entity_id is None

    else:
        changes, version = svc._restore_graph(db, **args)

        assert row.merged_into_entity_id == parent_id
        assert row.merged_at == now
        assert row.merged_by_user_id == user_id

        record.assert_called_once()

        kwargs = record.call_args.kwargs

        assert kwargs["organization_id"] == organization_id
        assert kwargs["knowledge_object_ids"] == {
            knowledge_object_id
        }
        assert kwargs["actor_user_id"] == user_id
        assert kwargs["created_at"] == now
        assert kwargs["changes"] == changes

        if scenario == "unchanged_snapshot":
            assert changes == []
            assert version == 1
        else:
            assert len(changes) == 1
            assert changes == [
                svc.graph_history.change(
                    "entity", str(entity_id), before, target
                )
            ]
            assert version == 3

    state.assert_called_once_with(revisions, 1)

    scoped.assert_called_once_with(
        db,
        kind="entity",
        record_id=entity_id,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
    )

    complete.assert_called_once_with("entity", target)
    shared.assert_called_once()
    apply.assert_called_once()

    db.commit.assert_not_called()
    db.delete.assert_not_called()