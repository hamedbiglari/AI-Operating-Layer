"""Regression tests for the RFC 8058 one-click unsubscribe endpoint."""
from __future__ import annotations

import uuid

from app.models.user import User
from app.services import email_campaign_service
from app.services.audit import record_audit_log as real_record_audit_log


def _post_one_click(client, token: str, body: str = "List-Unsubscribe=One-Click"):
    return client.post(
        "/api/v1/email/one-click-unsubscribe",
        params={"token": token},
        content=body,
        headers={"content-type": "application/x-www-form-urlencoded"},
    )


def test_one_click_unsubscribe_rejects_request_without_one_click_marker(
    client, db_session, register_org,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    before = user.marketing_optout_at
    token = email_campaign_service._unsubscribe_token(user.id)

    response = _post_one_click(client, token, body="List-Unsubscribe=manual")

    assert response.status_code == 400
    db_session.refresh(user)
    assert user.marketing_optout_at == before


def test_one_click_unsubscribe_marks_existing_user_and_records_audit(
    client, db_session, register_org, monkeypatch,
):
    import app.api.v1.email_campaigns as api

    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    before = user.marketing_optout_at
    token = email_campaign_service._unsubscribe_token(user.id)

    audit_calls = []

    def audit_spy(db, **kwargs):
        audit_calls.append(kwargs)
        return real_record_audit_log(db, **kwargs)

    monkeypatch.setattr(api, "record_audit_log", audit_spy)

    response = _post_one_click(client, token)

    assert response.status_code == 204
    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed is not None
    assert refreshed.marketing_optout_at is not None
    assert refreshed.marketing_optout_at != before
    assert audit_calls == [{
        "organization_id": user.organization_id,
        "user_id": user.id,
        "action": "email.marketing_opted_out",
        "resource_type": "email_preferences",
        "resource_id": user.id,
    }]


def test_one_click_unsubscribe_for_unknown_user_is_successful_noop(
    client, db_session, monkeypatch,
):
    import app.api.v1.email_campaigns as api

    missing_user_id = uuid.uuid4()
    assert db_session.get(User, missing_user_id) is None
    token = email_campaign_service._unsubscribe_token(missing_user_id)

    audit_calls = []
    monkeypatch.setattr(
        api,
        "record_audit_log",
        lambda *args, **kwargs: audit_calls.append((args, kwargs)),
    )

    response = _post_one_click(client, token)

    assert response.status_code == 204
    assert audit_calls == []
    assert db_session.get(User, missing_user_id) is None
