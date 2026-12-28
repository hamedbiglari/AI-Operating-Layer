"""Regression tests for readiness payload database failure handling."""

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import health
from app.core.config import settings
from app.db.session import get_db


class DatabaseUnavailable(RuntimeError):
    pass


class _FailingSession:
    def execute(self, statement):
        raise DatabaseUnavailable("database unavailable")


class _RecordingSession:
    def __init__(self) -> None:
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)


def test_readiness_payload_reports_database_exception(monkeypatch) -> None:
    monkeypatch.setattr(health, "_redis_status", lambda: "ok")

    payload, is_ready = health._readiness_payload(_FailingSession())

    assert is_ready is False
    assert payload["status"] == "degraded"
    assert payload["database"] == "error: DatabaseUnavailable"
    assert payload["redis"] == "ok"
    assert payload["app"] == settings.APP_NAME
    assert payload["env"] == settings.APP_ENV


def test_readiness_payload_allows_redis_degradation(monkeypatch) -> None:
    monkeypatch.setattr(
        health,
        "_redis_status",
        lambda: "degraded: ConnectionError",
    )
    db = _RecordingSession()

    payload, is_ready = health._readiness_payload(db)

    assert is_ready is True
    assert payload["status"] == "ok"
    assert payload["database"] == "ok"
    assert payload["redis"] == "degraded: ConnectionError"
    assert len(db.statements) == 1
    assert "SELECT 1" in str(db.statements[0])


@pytest.mark.parametrize(
    "path",
    ["/api/v1/health/ready", "/api/v1/health"],
)
def test_readiness_endpoint_returns_503_when_database_fails(
    monkeypatch,
    raw_client: TestClient,
    path: str,
) -> None:
    monkeypatch.setattr(health, "_redis_status", lambda: "ok")
    monkeypatch.setitem(
        raw_client.app.dependency_overrides,
        get_db,
        lambda: _FailingSession(),
    )

    response = raw_client.get(path)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "error: DatabaseUnavailable"
    assert body["redis"] == "ok"
    assert body["app"] == settings.APP_NAME
    assert body["env"] == settings.APP_ENV
