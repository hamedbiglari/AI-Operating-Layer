import uuid


def _register_org(client):
    suffix = uuid.uuid4().hex
    email = f"outbox-kick-{suffix}@acme.dev"
    response = client.post(
        "/api/v1/auth/register-organization",
        json={
            "organization_name": f"Outbox Kick {suffix}",
            "owner_email": email,
            "owner_name": "Owner",
            "owner_password": "supersecret123",
        },
    )
    assert response.status_code == 201, response.text
    return email


def _patch_dispatch_delay(monkeypatch, delay):
    from app.workers.tasks import dispatch_email_outbox

    monkeypatch.setattr(dispatch_email_outbox, "delay", delay)


def test_login_dispatches_outbox_kick_after_successful_login(client, monkeypatch):
    email = _register_org(client)
    calls = []

    def record_delay(*args, **kwargs):
        calls.append((args, kwargs))

    _patch_dispatch_delay(monkeypatch, record_delay)

    response = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "supersecret123"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["access_token"]
    assert len(calls) == 1


def test_login_succeeds_when_outbox_dispatch_kick_raises(client, monkeypatch):
    email = _register_org(client)
    calls = []

    def fail_delay(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("email worker unavailable")

    _patch_dispatch_delay(monkeypatch, fail_delay)

    response = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "supersecret123"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["token_type"] == "bearer"
    assert response.json()["access_token"]
    assert len(calls) == 1
