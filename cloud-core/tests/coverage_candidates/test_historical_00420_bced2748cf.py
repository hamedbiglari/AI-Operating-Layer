import contextlib

import pytest


def test_dispatch_support_channel_outbox_opens_session_and_delegates(db_session, monkeypatch):
    from app.services import support_channel_service
    from app.workers import tasks

    observed = {}
    expected = {"processed": 3, "sent": 2, "failed": 1}
    lifecycle = []

    def fake_process_outbox(db, *, limit):
        observed["db"] = db
        observed["limit"] = limit
        return expected

    @contextlib.contextmanager
    def session_context():
        lifecycle.append("enter")
        try:
            yield db_session
        finally:
            lifecycle.append("exit")

    monkeypatch.setattr(support_channel_service, "process_outbox", fake_process_outbox)
    monkeypatch.setattr(tasks, "SessionLocal", session_context)

    result = tasks.dispatch_support_channel_outbox(limit=7)

    assert result == expected
    assert observed == {"db": db_session, "limit": 7}
    assert lifecycle == ["enter", "exit"]


def test_dispatch_support_channel_outbox_uses_default_limit(db_session, monkeypatch):
    from app.services import support_channel_service
    from app.workers import tasks

    observed = {}
    expected = {"processed": 0, "sent": 0, "failed": 0}

    def fake_process_outbox(db, *, limit):
        observed["db"] = db
        observed["limit"] = limit
        return expected

    @contextlib.contextmanager
    def session_context():
        yield db_session

    monkeypatch.setattr(support_channel_service, "process_outbox", fake_process_outbox)
    monkeypatch.setattr(tasks, "SessionLocal", session_context)

    result = tasks.dispatch_support_channel_outbox()

    assert result == expected
    assert observed == {"db": db_session, "limit": 100}
