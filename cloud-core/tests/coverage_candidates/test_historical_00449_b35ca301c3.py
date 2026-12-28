from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, status

from app.api.v1 import devices
from app.models.user import User


def test_limit_raises_rate_limited_response_with_retry_after(monkeypatch):
    user_id = uuid4()
    user = User(id=user_id)
    calls = []

    def deny_request(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(allowed=False, retry_after=17)

    monkeypatch.setattr("app.security.rate_limit.check_rate_limit", deny_request)

    with pytest.raises(HTTPException) as exc_info:
        devices._limit(user)

    error = exc_info.value
    assert error.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert error.detail == {
        "code": "rate_limited",
        "message": "Too many device requests.",
    }
    assert error.headers == {"Retry-After": "17"}
    assert calls == [
        {"installation_id": f"device-challenge:{user_id}", "limit": 30, "window_seconds": 60}
    ]
