from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services import chat_service as svc


@pytest.fixture
def fake_db():
    return SimpleNamespace()


def test_give_feedback_rejects_when_feedback_is_disabled(monkeypatch, fake_db):
    monkeypatch.setattr(
        svc,
        "_require_enabled",
        lambda _db, _organization_id: SimpleNamespace(collect_feedback=False),
    )

    convo = SimpleNamespace(organization_id=uuid.uuid4())
    user = SimpleNamespace(id=uuid.uuid4())
    message = SimpleNamespace(id=uuid.uuid4(), role="assistant")

    with pytest.raises(HTTPException) as exc:
        svc.give_feedback(
            fake_db,
            convo=convo,
            user=user,
            message=message,
            rating="up",
            note=None,
        )

    assert exc.value.status_code == 403
    assert exc.value.detail == "Answer feedback is switched off for this account."


def test_give_feedback_rejects_non_assistant_message(monkeypatch, fake_db):
    monkeypatch.setattr(
        svc,
        "_require_enabled",
        lambda _db, _organization_id: SimpleNamespace(collect_feedback=True),
    )

    convo = SimpleNamespace(organization_id=uuid.uuid4())
    user = SimpleNamespace(id=uuid.uuid4())
    message = SimpleNamespace(id=uuid.uuid4(), role="user")

    with pytest.raises(HTTPException) as exc:
        svc.give_feedback(
            fake_db,
            convo=convo,
            user=user,
            message=message,
            rating="up",
            note=None,
        )

    assert exc.value.status_code == 400
    assert exc.value.detail == "Feedback applies to an assistant answer."
