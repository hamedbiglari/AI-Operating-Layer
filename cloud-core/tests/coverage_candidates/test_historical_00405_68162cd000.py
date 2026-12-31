from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import knowledge_sharing_service as svc


@pytest.fixture
def scope():
    return {
        "organization_id": uuid4(),
        "user_id": uuid4(),
        "knowledge_object_id": uuid4(),
    }


@pytest.fixture
def db():
    return MagicMock()


def _query_result(rows):
    return SimpleNamespace(all=lambda: rows)


def test_list_owned_shares_serializes_rows_in_query_order(
    monkeypatch, db, scope
):
    created_early = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    created_late = datetime(2026, 1, 3, 3, 4, 5, tzinfo=timezone.utc)
    revoked_at = datetime(2026, 1, 4, 3, 4, 5, tzinfo=timezone.utc)

    active_row = SimpleNamespace(
        id=uuid4(),
        knowledge_object_id=scope["knowledge_object_id"],
        created_at=created_early,
        revoked_at=None,
    )
    active_recipient = SimpleNamespace(
        id=uuid4(),
        email="active@example.test",
        name="Active Recipient",
    )
    revoked_row = SimpleNamespace(
        id=uuid4(),
        knowledge_object_id=scope["knowledge_object_id"],
        created_at=created_late,
        revoked_at=revoked_at,
    )
    revoked_recipient = SimpleNamespace(
        id=uuid4(),
        email="revoked@example.test",
        name="Revoked Recipient",
    )

    db.execute.return_value = _query_result(
        [
            (active_row, active_recipient),
            (revoked_row, revoked_recipient),
        ]
    )

    ownership_check = {}

    def fake_get_knowledge_object_or_404(db_arg, **kwargs):
        ownership_check["db"] = db_arg
        ownership_check["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(
        svc,
        "get_knowledge_object_or_404",
        fake_get_knowledge_object_or_404,
    )

    result = svc.list_owned_shares(
        db,
        organization_id=scope["organization_id"],
        user_id=scope["user_id"],
        knowledge_object_id=scope["knowledge_object_id"],
    )

    assert ownership_check == {
        "db": db,
        "kwargs": {
            "object_id": scope["knowledge_object_id"],
            "organization_id": scope["organization_id"],
            "user_id": scope["user_id"],
        },
    }
    assert result == [
        {
            "id": str(active_row.id),
            "knowledge_object_id": str(scope["knowledge_object_id"]),
            "recipient_user_id": str(active_recipient.id),
            "recipient_email": "active@example.test",
            "recipient_name": "Active Recipient",
            "created_at": created_early,
            "revoked_at": None,
            "active": True,
        },
        {
            "id": str(revoked_row.id),
            "knowledge_object_id": str(scope["knowledge_object_id"]),
            "recipient_user_id": str(revoked_recipient.id),
            "recipient_email": "revoked@example.test",
            "recipient_name": "Revoked Recipient",
            "created_at": created_late,
            "revoked_at": revoked_at,
            "active": False,
        },
    ]

    db.execute.assert_called_once()
    statement = db.execute.call_args.args[0]
    compiled = statement.compile()
    sql = str(compiled)
    params = list(compiled.params.values())

    assert "JOIN" in sql
    assert "WHERE" in sql
    assert "ORDER BY" in sql
    assert scope["organization_id"] in params
    assert scope["knowledge_object_id"] in params
    assert scope["user_id"] in params
    db.commit.assert_not_called()


def test_list_owned_shares_returns_empty_list(monkeypatch, db, scope):
    db.execute.return_value = _query_result([])
    monkeypatch.setattr(
        svc,
        "get_knowledge_object_or_404",
        lambda *args, **kwargs: object(),
    )

    assert svc.list_owned_shares(
        db,
        organization_id=scope["organization_id"],
        user_id=scope["user_id"],
        knowledge_object_id=scope["knowledge_object_id"],
    ) == []

    db.execute.assert_called_once()
    db.commit.assert_not_called()


def test_list_owned_shares_propagates_ownership_failure(
    monkeypatch, db, scope
):
    def reject_ownership(*args, **kwargs):
        raise HTTPException(status_code=404, detail="knowledge object not found")

    monkeypatch.setattr(
        svc, "get_knowledge_object_or_404", reject_ownership
    )

    with pytest.raises(HTTPException) as exc:
        svc.list_owned_shares(
            db,
            organization_id=scope["organization_id"],
            user_id=scope["user_id"],
            knowledge_object_id=scope["knowledge_object_id"],
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "knowledge object not found"
    db.execute.assert_not_called()
    db.commit.assert_not_called()
