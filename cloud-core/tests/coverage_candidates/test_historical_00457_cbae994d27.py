"""Dependency contract tests for the Redis readiness probe."""

import sys
import types

import pytest

from app.api.v1 import health


class _RedisClient:
    def __init__(self, ping_result=None, ping_error=None):
        self.ping_result = ping_result
        self.ping_error = ping_error
        self.ping_calls = 0

    def ping(self):
        self.ping_calls += 1
        if self.ping_error is not None:
            raise self.ping_error
        return self.ping_result


@pytest.mark.parametrize("ping_result", [True, "PONG"])
def test_redis_status_returns_ok_after_successful_ping(monkeypatch, ping_result):
    client = _RedisClient(ping_result=ping_result)
    calls = []

    class RedisFactory:
        @staticmethod
        def from_url(url, **kwargs):
            calls.append((url, kwargs))
            return client

    monkeypatch.setitem(sys.modules, "redis", types.SimpleNamespace(Redis=RedisFactory))
    monkeypatch.setattr(health.settings, "REDIS_URL", "redis://example.test:6379/4")

    assert health._redis_status() == "ok"
    assert calls == [
        (
            "redis://example.test:6379/4",
            {"socket_connect_timeout": 0.25, "socket_timeout": 0.25},
        )
    ]
    assert client.ping_calls == 1


@pytest.mark.parametrize("failure_point", ["client_construction", "ping"])
def test_redis_status_reports_exception_class_without_leaking_message(
    monkeypatch, failure_point
):
    secret_detail = "private-hostname-and-token"

    class RedisFactory:
        @staticmethod
        def from_url(url, **kwargs):
            if failure_point == "client_construction":
                raise ConnectionError(secret_detail)
            return _RedisClient(ping_error=TimeoutError(secret_detail))

    monkeypatch.setitem(sys.modules, "redis", types.SimpleNamespace(Redis=RedisFactory))

    result = health._redis_status()
    expected_class = "ConnectionError" if failure_point == "client_construction" else "TimeoutError"
    assert result == f"degraded: {expected_class}"
    assert secret_detail not in result


def test_redis_status_reports_import_failure(monkeypatch):
    real_import = __import__

    def import_without_redis(name, *args, **kwargs):
        if name == "redis":
            raise ModuleNotFoundError("redis package unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", import_without_redis)

    assert health._redis_status() == "degraded: ModuleNotFoundError"
