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
        "owner_user_id": uuid4(),
        "knowledge_object_id": uuid4(),
        "share_id": uuid4(),
    }


def test_revoke_knowledge_share_missing_row_raises_not_found(monkeypatch, scope):
    db = MagicMock()
    db.scalar.return_value = None
    audit = MagicMock()
    monkeypatch.setattr(svc, "record_audit_log", audit)

    with pytest.raises(HTTPException) as exc:
        svc.revoke_knowledge_share(db, **scope)

    assert exc.value.status_code == 404
    assert exc.value.detail == "Share not found"
    db.scalar.assert_called_once()
    audit.assert_not_called()
    db.commit.assert_not_called()


def test_revoke_knowledge_share_marks_active_share_revoked_and_audits(monkeypatch, scope):
    db = MagicMock()
    recipient_user_id = uuid4()
    row = SimpleNamespace(
        id=scope["share_id"],
        recipient_user_id=recipient_user_id,
        revoked_at=None,
    )
    db.scalar.return_value = row
    audit = MagicMock()
    monkeypatch.setattr(svc, "record_audit_log", audit)

    before = datetime.now(timezone.utc)
    result = svc.revoke_knowledge_share(db, **scope)
    after = datetime.now(timezone.utc)

    assert result is None
    assert row.revoked_at is not None
    assert row.revoked_at.tzinfo is timezone.utc
    assert before <= row.revoked_at <= after
    audit.assert_called_once_with(
        db,
        organization_id=scope["organization_id"],
        user_id=scope["owner_user_id"],
        action="knowledge_object.share_revoked",
        resource_type="knowledge_object_share",
        resource_id=row.id,
        new_value={
            "knowledge_object_id": str(scope["knowledge_object_id"]),
            "recipient_user_id": str(recipient_user_id),
            "scope": "chat_answers",
        },
    )
    db.commit.assert_called_once_with()


def test_revoke_knowledge_share_already_revoked_is_idempotent(monkeypatch, scope):
    db = MagicMock()
    original_revoked_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    row = SimpleNamespace(
        id=scope["share_id"],
        recipient_user_id=uuid4(),
        revoked_at=original_revoked_at,
    )
    db.scalar.return_value = row
    audit = MagicMock()
    monkeypatch.setattr(svc, "record_audit_log", audit)

    result = svc.revoke_knowledge_share(db, **scope)

    assert result is None
    assert row.revoked_at is original_revoked_at
    db.scalar.assert_called_once()
    audit.assert_not_called()
    db.commit.assert_not_called()
