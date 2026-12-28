import pytest


class _TrackingSession:
    def __init__(self) -> None:
        self.entered = False
        self.closed = False
        self.exit_exc_type = None

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.closed = True
        self.exit_exc_type = exc_type
        return False


def test_purge_expired_support_channel_link_tokens_delegates_to_service(monkeypatch):
    from app.services import support_channel_service
    from app.workers import tasks

    session = _TrackingSession()
    session_factory_calls = []
    service_calls = []

    def session_factory():
        session_factory_calls.append(True)
        return session

    def purge_expired_link_tokens(db):
        service_calls.append(db)
        return 7

    monkeypatch.setattr(tasks, "SessionLocal", session_factory)
    monkeypatch.setattr(
        support_channel_service,
        "purge_expired_link_tokens",
        purge_expired_link_tokens,
    )

    result = tasks.purge_expired_support_channel_link_tokens.run()

    assert result == 7
    assert session_factory_calls == [True]
    assert service_calls == [session]
    assert session.entered is True
    assert session.closed is True
    assert session.exit_exc_type is None


def test_purge_expired_support_channel_link_tokens_closes_session_on_service_error(monkeypatch):
    from app.services import support_channel_service
    from app.workers import tasks

    session = _TrackingSession()
    service_calls = []

    def purge_expired_link_tokens(db):
        service_calls.append(db)
        raise RuntimeError("purge failed")

    monkeypatch.setattr(tasks, "SessionLocal", lambda: session)
    monkeypatch.setattr(
        support_channel_service,
        "purge_expired_link_tokens",
        purge_expired_link_tokens,
    )

    with pytest.raises(RuntimeError, match="purge failed"):
        tasks.purge_expired_support_channel_link_tokens.run()

    assert service_calls == [session]
    assert session.entered is True
    assert session.closed is True
    assert session.exit_exc_type is RuntimeError
