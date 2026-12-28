import re
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.auth_session import AuthSession
from app.models.user import User
from app.services import signup_code_service

COOKIE = settings.SESSION_COOKIE_NAME
PATH = settings.session_cookie_path


def _sessions(db_session):
    return db_session.execute(select(AuthSession)).scalars().all()


@pytest.mark.parametrize(
    ("kind", "expected_status", "expected_detail"),
    [
        ("expired", 410, "That code has expired. Request a new one."),
        ("too_many_attempts", 429, "Too many wrong codes. Request a new one."),
        ("conflict", 409, "That email address is already registered."),
        ("invalid", 401, "That code is not valid."),
    ],
)
def test_signup_session_verify_rejects_non_success_outcomes_without_creating_session(
    client, db_session, monkeypatch, kind, expected_status, expected_detail
):
    captured = {}

    def fake_verify(db, *, email, code):
        captured["email"] = email
        captured["code"] = code
        return SimpleNamespace(kind=kind)

    monkeypatch.setattr(signup_code_service, "verify_signup", fake_verify)
    before = _sessions(db_session)

    response = client.post(
        "/api/v1/auth/signup/session/verify",
        json={"owner_email": "signup-owner@example.com", "code": "12345678"},
    )

    assert response.status_code == expected_status
    assert expected_detail in response.text
    assert captured == {
        "email": "signup-owner@example.com",
        "code": "12345678",
    }
    assert COOKIE not in response.headers.get("set-cookie", "")
    assert len(_sessions(db_session)) == len(before)


def test_signup_session_verify_creates_browser_session_and_returns_token(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    email = org["user"]["email"]
    user_id = org["user"]["id"]
    captured = {}

    def fake_verify(db, *, email, code):
        captured["email"] = email
        captured["code"] = code
        user = db.execute(select(User).where(User.email == email)).scalar_one()
        return SimpleNamespace(kind="ok", user=user)

    monkeypatch.setattr(signup_code_service, "verify_signup", fake_verify)
    before = _sessions(db_session)

    response = client.post(
        "/api/v1/auth/signup/session/verify",
        json={"owner_email": email, "code": "87654321"},
    )

    assert response.status_code == 201, response.text
    assert captured == {"email": email, "code": "87654321"}

    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["expires_in_minutes"] == settings.BROWSER_ACCESS_TOKEN_EXPIRE_MINUTES

    set_cookie = response.headers.get("set-cookie", "")
    assert "httponly" in set_cookie.lower()
    assert f"path={PATH}".lower() in set_cookie.lower()
    assert client.cookies.get(COOKIE, path=PATH)
    assert body["access_token"] not in set_cookie

    after = _sessions(db_session)
    assert len(after) == len(before) + 1
    created = after[-1]
    assert str(created.user_id) == str(user_id)
    assert re.fullmatch(r"[0-9a-f]{64}", created.token_hash)

    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["user"]["email"] == email
