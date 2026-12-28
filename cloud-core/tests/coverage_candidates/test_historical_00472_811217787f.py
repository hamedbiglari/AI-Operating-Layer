from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.v1 import network_check as network_check_module


@pytest.mark.parametrize("retry_after", [1, 23, 60])
def test_network_check_raises_429_with_retry_after_when_rate_limited(monkeypatch, retry_after):
    captured = {}

    def deny_request(*, installation_id, limit):
        captured["installation_id"] = installation_id
        captured["limit"] = limit
        return SimpleNamespace(allowed=False, retry_after=retry_after)

    monkeypatch.setattr(network_check_module, "client_ip", lambda request: "192.0.2.14")
    monkeypatch.setattr(network_check_module, "check_rate_limit", deny_request)
    request = Request({"type": "http", "http_version": "1.1", "method": "GET", "scheme": "http",
                       "path": "/auth/network-check", "raw_path": b"/auth/network-check",
                       "query_string": b"", "headers": [], "server": ("testserver", 80),
                       "client": ("192.0.2.14", 12345)})

    with pytest.raises(HTTPException) as exc_info:
        network_check_module.network_check(request)

    assert exc_info.value.status_code == 429
    assert exc_info.value.detail == "Too many checks."
    assert exc_info.value.headers == {"Retry-After": str(retry_after)}
    assert captured == {"installation_id": "network-check:192.0.2.14", "limit": 60}
