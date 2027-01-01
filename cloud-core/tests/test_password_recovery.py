from uuid import UUID

from sqlalchemy import select

from app.models.auth_session import AuthSession
from app.models.password_reset import PasswordResetRequest
from app.models.user import User
from app.services import auth_session_service
from app.services import password_reset_service as recovery


def test_password_recovery_consumes_link_and_invalidates_access(
    client, db_session, register_org, monkeypatch,
):
    account = register_org()
    user = db_session.get(User, UUID(account["user"]["id"]))
    messages = []
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: messages.append(message))

    assert recovery.issue(db_session, user) == "sent"
    token = messages[0]["body"].split("#token=", 1)[1].split()[0]
    stored = db_session.scalar(select(PasswordResetRequest).where(
        PasswordResetRequest.user_id == user.id))
    assert stored.token_hash == recovery._hash(token)
    assert stored.token_hash != token
    version = user.auth_version
    browser_session = auth_session_service.start(db_session, user=user, session_kind="browser")
    native_session = auth_session_service.start(db_session, user=user, session_kind="native")
    client.cookies.set(recovery.settings.SESSION_COOKIE_NAME, browser_session.cookie,
                       path=recovery.settings.session_cookie_path)

    assert recovery.confirm(db_session, token=token, new_password="replacement test password")
    assert not recovery.confirm(db_session, token=token, new_password="second test password")
    assert user.auth_version == version + 1
    assert client.get("/api/v1/users/me", headers=account["headers"]).status_code == 401
    assert client.post("/api/v1/auth/session/refresh").status_code == 401
    assert client.post("/api/v1/auth/native/session/refresh",
                       json={"refresh_token": native_session.cookie}).status_code == 401
    for session_id in (browser_session.session.id, native_session.session.id):
        session = db_session.get(AuthSession, session_id, populate_existing=True)
        assert session.revoked_at is not None
        assert session.revoked_reason == "password_reset"

def test_password_recovery_page_has_request_form_and_isolated_headers(client):
    page = client.get("/api/v1/auth/password-reset")
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert 'id="request"' in page.text
    assert "history.replaceState" in page.text


def test_password_recovery_expiry_and_account_throttle(
    db_session, register_org, monkeypatch,
):
    from datetime import datetime, timedelta, timezone

    account = register_org()
    user = db_session.get(User, UUID(account["user"]["id"]))
    messages = []
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: messages.append(message))

    for _ in range(recovery.MAX_PER_HOUR):
        assert recovery.issue(db_session, user) == "sent"
    assert recovery.issue(db_session, user) == "rate_limited"
    assert len(messages) == recovery.MAX_PER_HOUR

    token = messages[-1]["body"].split("#token=", 1)[1].split()[0]
    row = db_session.scalar(select(PasswordResetRequest).where(
        PasswordResetRequest.token_hash == recovery._hash(token)))
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()
    version = user.auth_version
    assert not recovery.confirm(db_session, token=token, new_password="replacement test password")
    assert user.auth_version == version

def test_public_recovery_hides_account_existence_and_limits_requests(
    client, db_session, register_org, monkeypatch,
):
    from contextlib import nullcontext
    from uuid import uuid4

    from app.api.v1 import password_recovery

    account = register_org()
    deliveries = []
    monkeypatch.setattr(password_recovery, "SessionLocal", lambda: nullcontext(db_session))
    monkeypatch.setattr(password_recovery, "client_ip", lambda request: f"recovery-test-{scope}")
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: deliveries.append(message))
    scope = uuid4()
    path = "/api/v1/auth/password-reset/request"
    known = client.post(path, json={"email": account["user"]["email"]})
    unknown = client.post(path, json={"email": "missing-recovery@example.dev"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() == {"status": "sent_if_account_exists"}
    assert [delivery["to"] for delivery in deliveries] == [account["user"]["email"]]
    for _ in range(3):
        assert client.post(path, json={"email": "missing-recovery@example.dev"}).status_code == 202
    limited = client.post(path, json={"email": account["user"]["email"]})
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    assert len(deliveries) == 1


def test_concurrent_password_recovery_consumes_only_once(db_engine, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4

    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from app.main import app

    email = f"recovery-{uuid4().hex}@example.dev"
    api = TestClient(app)
    registered = api.post("/api/v1/auth/register-organization", json={
        "organization_name": "Concurrent recovery " + email,
        "owner_email": email,
        "owner_name": "Owner",
        "owner_password": "original test password",
    })
    assert registered.status_code == 201, registered.text
    user_id = UUID(registered.json()["user"]["id"])
    deliveries = []
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: deliveries.append(message))
    with Session(db_engine) as db:
        user = db.get(User, user_id)
        version = user.auth_version
        assert recovery.issue(db, user) == "sent"
    token = deliveries[0]["body"].split("#token=", 1)[1].split()[0]
    start = Barrier(2)

    def confirm(password):
        with Session(db_engine) as db:
            start.wait(timeout=10)
            return recovery.confirm(db, token=token, new_password=password)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(confirm, ["first test password", "second test password"]))
    assert sorted(results) == [False, True]
    with Session(db_engine) as db:
        assert db.get(User, user_id).auth_version == version + 1
    assert len(deliveries) == 2


def test_public_recovery_url_policy(monkeypatch):
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.settings, "APP_ENV", "production")
    reset_path = "/api/v1/auth/password-reset"
    for url in (
        f"https://[invalid{reset_path}",
        f"https://user:pass@accounts.example.test{reset_path}",
        f"https://accounts.example.test{reset_path}?source=email",
        f"https://accounts.example.test{reset_path}#old",
        "https://accounts.example.test/wrong-path",
        f"http://127.0.0.1{reset_path}",
    ):
        monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL", url)
        assert not recovery.available(), url

    monkeypatch.setattr(recovery.settings, "APP_ENV", "development")
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL", f"http://127.0.0.1{reset_path}")
    assert recovery.available()
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL", f"http://accounts.example.test{reset_path}")
    assert not recovery.available()


def test_failed_replacement_delivery_preserves_previous_link(raw_client, db_engine, monkeypatch):
    from uuid import uuid4

    from sqlalchemy.orm import Session

    email = f"recovery-retry-{uuid4().hex}@example.dev"
    registered = raw_client.post("/api/v1/auth/register-organization", json={
        "organization_name": "Recovery retry " + email,
        "owner_email": email,
        "owner_name": "Owner",
        "owner_password": "original test password",
    })
    assert registered.status_code == 201, registered.text
    user_id = UUID(registered.json()["user"]["id"])
    messages = []
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: messages.append(message))
    with Session(db_engine) as db:
        assert recovery.issue(db, db.get(User, user_id)) == "sent"
    token = messages[0]["body"].split("#token=", 1)[1].split()[0]

    def fail_delivery(**message):
        raise recovery.email_delivery.DeliveryFailed("temporary delivery failure")

    monkeypatch.setattr(recovery.email_delivery, "send", fail_delivery)
    with Session(db_engine) as db:
        assert recovery.issue(db, db.get(User, user_id)) == "unavailable"
    with Session(db_engine) as db:
        requests = db.scalars(select(PasswordResetRequest).where(
            PasswordResetRequest.user_id == user_id,
        )).all()
        assert len(requests) == 1
        assert requests[0].consumed_at is None
        version = db.get(User, user_id).auth_version
        assert recovery.confirm(db, token=token, new_password="replacement test password")
    with Session(db_engine) as db:
        assert db.get(User, user_id).auth_version == version + 1
        assert not recovery.confirm(db, token=token, new_password="another test password")


def test_recovery_confirmation_utf8_boundary_and_replay(client, db_session, register_org, monkeypatch):
    from uuid import uuid4

    from app.api.v1 import password_recovery

    account = register_org()
    user = db_session.get(User, UUID(account["user"]["id"]))
    version = user.auth_version
    scope = str(uuid4())
    monkeypatch.setattr(password_recovery, "client_ip", lambda request: scope)
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    messages = []
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: messages.append(message))
    assert recovery.issue(db_session, user) == "sent"
    token = messages[0]["body"].split("#token=", 1)[1].split()[0]
    path = "/api/v1/auth/password-reset/confirm"
    password = "\u00e9" * 36
    payload = {"token": token, "new_password": password}
    invalid = client.post(path, json={**payload, "new_password": password + "x"})
    assert invalid.status_code == 422
    assert invalid.json()["details"] == [{"loc": ["body", "new_password"], "type": "value_error"}]
    assert token not in invalid.text
    assert password not in invalid.text
    assert user.auth_version == version
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "password_updated"}
    assert user.auth_version == version + 1
    assert len(messages) == 2
    replay = client.post(path, json=payload)
    assert replay.status_code == 400
    assert replay.json()["error"]["message"] == "Recovery link is invalid, expired or already used"
    assert user.auth_version == version + 1
    assert len(messages) == 2


def test_recovery_unavailable_and_confirmation_limits(client, db_session, register_org, monkeypatch):
    from uuid import uuid4

    from app.api.v1 import password_recovery

    scope = str(uuid4())
    monkeypatch.setattr(password_recovery, "client_ip", lambda request: scope)
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL", "")
    user = db_session.get(User, UUID(register_org()["user"]["id"]))
    version = user.auth_version
    path = "/api/v1/auth/password-reset"
    response = client.post(path + "/request", json={"email": user.email})
    assert response.status_code == 503
    assert recovery.issue(db_session, user) == "unavailable"
    for length in (39, 81):
        assert not recovery.confirm(db_session, token="a" * length, new_password="replacement test password")
    payload = {"token": "a" * 40, "new_password": "replacement test password"}
    for _ in range(10):
        assert client.post(path + "/confirm", json=payload).status_code == 400
    limited = client.post(path + "/confirm", json=payload)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    assert user.auth_version == version
    assert db_session.scalar(select(PasswordResetRequest).where(PasswordResetRequest.user_id == user.id)) is None
