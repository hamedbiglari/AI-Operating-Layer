from __future__ import annotations

import uuid

import pytest

from app.services.auth_session_service import _split


@pytest.mark.parametrize(
    "cookie",
    [
        "not-a-uuid.secret",
        "1234.secret",
        "zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz.secret",
    ],
)
def test_split_rejects_invalid_uuid_heads(cookie: str) -> None:
    assert _split(cookie) is None


@pytest.mark.parametrize("cookie", [None, "", "   ", ".secret", "valid.secret.extra", "valid."])
def test_split_rejects_malformed_cookie_shapes(cookie: str | None) -> None:
    assert _split(cookie) is None


def test_split_trims_cookie_and_preserves_secret_verbatim() -> None:
    session_id = uuid.uuid4()
    secret = "secret-value_with+symbols"

    assert _split(f"  {session_id}.{secret}  ") == (session_id, secret)
