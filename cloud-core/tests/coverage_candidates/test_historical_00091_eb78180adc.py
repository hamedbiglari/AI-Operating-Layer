import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.auth_session import AuthSession
from app.services import email_delivery

COOKIE = settings.SESSION_COOKIE_NAME
PATH = settings.session_cookie_path
ENDPOINT = "/api/v1/auth/session/persistence"


@pytest.fixture()
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(email_delivery, "send", lambda **kw: sent.append(kw))
    return sent


def _code(outbox):
    return re.search(r"\b(\d{8})\b", outbox[-1]["body"]).group(1)


def _set_cookie_headers(response):
    get_list = getattr(response.headers, "get_list", None)
    if callable(get_list):
        headers = get_list("set-cookie")
    else:
        headers = [response.headers.get("set-cookie", "")]
    return [
        header
        for header in headers
        if header and re.match(rf"\s*{re.escape(COOKIE)}=", header)
    ]


def _cookie_from_response(response):
    for header in _set_cookie_headers(response):
        match = re.match(rf"\s*{re.escape(COOKIE)}=([^;]*)", header)
        if match:
            value = match.group(1).strip().strip('"')
            return value or None
    return None


def _set_cookie_text(response):
    return "\n".join(_set_cookie_headers(response)).lower()


def _open(client, register_org, outbox):
    org = register_org()
    email = org["user"]["email"]
    request = client.post("/api/v1/auth/login-code/request", json={"email": email})
    assert request.status_code == 202
    response = client.post(
        "/api/v1/auth/session",
        json={
            "email": email,
            "challenge": request.json()["challenge"],
            "code": _code(outbox),
        },
    )
    assert response.status_code == 200, response.text
    cookie = _cookie_from_response(response)
    assert cookie
    return org, email, response, cookie


def _put_with_cookie(client, cookie, keep_signed_in):
    client.cookies.clear()
    headers = {}
    if cookie is not None:
        headers["Cookie"] = f"{COOKIE}={cookie}"
    return client.put(
        ENDPOINT,
        json={"keep_signed_in": keep_signed_in},
        headers=headers,
    )


def _latest_session(db_session):
    return db_session.execute(select(AuthSession)).scalars().all()[-1]


def _utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@pytest.mark.parametrize(
    "keep_signed_in,min_remaining,max_remaining",
    [
        (False, timedelta(minutes=30), timedelta(hours=2)),
        (True, timedelta(days=20), timedelta(days=31)),
    ],
)
def test_choose_session_persistence_sets_cookie_and_bounded_expiry(
    client, register_org, outbox, db_session,
    keep_signed_in, min_remaining, max_remaining,
):
    _, _, _, cookie = _open(client, register_org, outbox)

    response = _put_with_cookie(client, cookie, keep_signed_in)
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["expires_in_minutes"] == settings.BROWSER_ACCESS_TOKEN_EXPIRE_MINUTES

    set_cookie = _set_cookie_text(response)
    assert f"{COOKIE}=".lower() in set_cookie
    assert "httponly" in set_cookie
    assert f"path={PATH}".lower() in set_cookie
    assert _cookie_from_response(response)
    assert body["access_token"] not in set_cookie

    session = _latest_session(db_session)
    remaining = _utc(session.expires_at) - datetime.now(timezone.utc)
    assert min_remaining < remaining <= max_remaining


def test_choose_session_persistence_is_one_time(client, register_org, outbox):
    _, _, _, cookie = _open(client, register_org, outbox)

    first = _put_with_cookie(client, cookie, True)
    assert first.status_code == 200, first.text

    rotated = _cookie_from_response(first)
    assert rotated
    assert rotated != cookie

    second = _put_with_cookie(client, rotated, False)
    assert second.status_code == 409
    assert "access_token" not in second.json()
    assert _cookie_from_response(second) is None


@pytest.mark.parametrize("cookie_value", [None, "not-a-real-session-cookie"])
def test_choose_session_persistence_rejects_missing_or_invalid_cookie_and_clears_it(
    client, cookie_value,
):
    response = _put_with_cookie(client, cookie_value, True)
    assert response.status_code == 401

    body = response.json()
    assert "access_token" not in body
    assert body.get("error", {}).get("code") == "UNAUTHORIZED"

    set_cookie = _set_cookie_text(response)
    assert f"{COOKIE}=".lower() in set_cookie
    assert "max-age=0" in set_cookie or "expires=" in set_cookie
    assert _cookie_from_response(response) is None
