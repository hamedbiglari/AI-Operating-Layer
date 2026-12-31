from contextlib import contextmanager

import pytest

from app.services import chat_deletion_service
from app.workers import tasks


def test_purge_expired_chat_conversations_uses_session_context_and_returns_result(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    expected_result = {"conversations_deleted": 2, "messages_deleted": 5}

    @contextmanager
    def session_context():
        events.append("enter")
        try:
            yield db_session
        finally:
            events.append("exit")

    def fake_purge_expired_conversations(db):
        events.append("purge")
        assert db is db_session
        return expected_result

    monkeypatch.setattr(tasks, "SessionLocal", session_context)
    monkeypatch.setattr(
        chat_deletion_service,
        "purge_expired_conversations",
        fake_purge_expired_conversations,
    )

    result = tasks.purge_expired_chat_conversations()

    assert result == expected_result
    assert events == ["enter", "purge", "exit"]


def test_purge_expired_chat_conversations_propagates_service_error_and_closes_session(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []

    @contextmanager
    def session_context():
        events.append("enter")
        try:
            yield db_session
        finally:
            events.append("exit")

    def failing_purge_expired_conversations(db):
        events.append("purge")
        assert db is db_session
        raise RuntimeError("purge failed")

    monkeypatch.setattr(tasks, "SessionLocal", session_context)
    monkeypatch.setattr(
        chat_deletion_service,
        "purge_expired_conversations",
        failing_purge_expired_conversations,
    )

    with pytest.raises(RuntimeError, match="purge failed"):
        tasks.purge_expired_chat_conversations()

    assert events == ["enter", "purge", "exit"]
