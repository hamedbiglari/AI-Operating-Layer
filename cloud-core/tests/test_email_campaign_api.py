"""API authorization, validation, consent, retry, and unsubscribe workflows."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models.lifecycle_email import EmailOutbox
from app.models.platform_admin import PlatformAdmin
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.services import email_campaign_service, email_delivery


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _outbox(db, user, *, status="failed"):
    row = EmailOutbox(
        organization_id=user.organization_id, user_id=user.id, recipient=user.email,
        kind="transactional", campaign_key="welcome", language="en", subject="Test message",
        text_body="Queued content", html_body=None, headers={}, idempotency_key=f"retry:{uuid.uuid4()}",
        status=status, scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        attempts=4, last_error="provider unavailable", locked_until=None,
    )
    db.add(row)
    db.flush()
    return row


def test_platform_admin_direct_message_is_idempotent_and_deliverable(
    client, db_session, register_org, monkeypatch,
):
    import app.api.v1.email_campaigns as api

    target, operator = register_org(), register_org()
    _grant(db_session, operator)
    monkeypatch.setattr(api, "_kick_email_outbox", lambda: None)
    user_id = target["user"]["id"]
    url = f"/api/v1/admin/email/users/{user_id}/send"
    request_id = str(uuid.uuid4())
    payload = {"request_id": request_id, "subject": "Account update", "body": "Please review your dashboard."}
    assert client.post(url, headers=target["headers"], json=payload).status_code == 403
    first = client.post(url, headers=operator["headers"], json=payload)
    assert first.status_code == 202, first.text
    assert first.json()["kind"] == "transactional"
    assert first.json()["campaign_key"] == "admin_message"
    repeated = client.post(url, headers=operator["headers"], json=payload)
    assert repeated.status_code == 202
    assert repeated.json()["id"] == first.json()["id"]
    assert client.post(url, headers=operator["headers"], json={
        **payload, "body": "Different text",
    }).status_code == 409
    assert client.post(url, headers=operator["headers"], json={
        **payload, "request_id": str(uuid.uuid4()), "subject": "Two\nlines",
    }).status_code == 422
    rows = db_session.query(EmailOutbox).filter(EmailOutbox.campaign_key == "admin_message").all()
    assert len(rows) == 1


def test_campaign_admin_routes_enforce_role_validate_templates_and_resolve_locale(
    client, db_session, register_org, monkeypatch,
):
    import app.api.v1.email_campaigns as api

    target, operator = register_org(), register_org()
    _grant(db_session, operator)
    target_user = db_session.get(User, uuid.UUID(target["user"]["id"]))
    db_session.add(UserPreferences(
        organization_id=target_user.organization_id, user_id=target_user.id, language="fa",
    ))
    db_session.flush()

    preferences = "/api/v1/users/me/marketing-preferences"
    initial = client.get(preferences, headers=target["headers"])
    assert initial.status_code == 200 and initial.json()["receive_product_updates"] is False
    opt_in = client.put(preferences, headers=target["headers"], json={"receive_product_updates": True})
    assert opt_in.status_code == 200 and opt_in.json()["receive_product_updates"] is True
    opt_out = client.put(preferences, headers=target["headers"], json={"receive_product_updates": False})
    assert opt_out.status_code == 200 and opt_out.json()["receive_product_updates"] is False

    listing_url = "/api/v1/admin/email/campaigns"
    assert client.get(listing_url, headers=target["headers"]).status_code == 403
    monkeypatch.setattr(api.email_delivery, "is_configured", lambda: False)
    listing = client.get(listing_url, headers=operator["headers"])
    assert listing.status_code == 200 and len(listing.json()["items"]) == 4
    assert next(item for item in listing.json()["items"]
                if item["campaign_key"] == "account_deletion_warning")["enabled"] is False
    assert listing.json()["smtp_configured"] is False
    saved = client.put("/api/v1/admin/email/campaigns/welcome", headers=operator["headers"], json={
        "subject_en": "Updated hello", "coupon_code": " spring-26 ", "enabled": True,
    })
    assert saved.status_code == 200 and saved.json()["coupon_code"] == "SPRING-26"
    assert saved.json()["subject_en"] == "Updated hello"
    cleared_coupon = client.put("/api/v1/admin/email/campaigns/welcome", headers=operator["headers"], json={
        "coupon_code": "   ",
    })
    assert cleared_coupon.status_code == 200 and cleared_coupon.json()["coupon_code"] is None
    invalid_delay = client.put("/api/v1/admin/email/campaigns/welcome", headers=operator["headers"], json={
        "delay_minutes": 525601,
    })
    assert invalid_delay.status_code == 422
    invalid_reactivation = client.put("/api/v1/admin/email/campaigns/inactive_90d",
                                      headers=operator["headers"], json={"inactivity_days": 29})
    assert invalid_reactivation.status_code == 422
    invalid_subject = client.put("/api/v1/admin/email/campaigns/welcome", headers=operator["headers"], json={
        "subject_en": "line one\nline two",
    })
    assert invalid_subject.status_code == 422
    assert client.put("/api/v1/admin/email/campaigns/unknown", headers=operator["headers"],
                      json={"enabled": False}).status_code == 404

    send_url = f"/api/v1/admin/email/campaigns/welcome/users/{target_user.id}/send"
    assert client.post(send_url, headers=target["headers"], json={"language": "auto"}).status_code == 403
    sent = client.post(send_url, headers=operator["headers"], json={"language": "auto"})
    assert sent.status_code == 202, sent.text
    assert sent.json()["language"] == "fa" and sent.json()["status"] == "pending"
    warning_url = f"/api/v1/admin/email/campaigns/account_deletion_warning/users/{target_user.id}/send"
    assert client.post(warning_url, headers=operator["headers"], json={"language": "en"}).status_code == 409
    enabled_warning = client.put(
        "/api/v1/admin/email/campaigns/account_deletion_warning",
        headers=operator["headers"], json={"enabled": True},
    )
    assert enabled_warning.status_code == 200
    assert client.post(warning_url, headers=target["headers"], json={"language": "en"}).status_code == 403
    warning = client.post(warning_url, headers=operator["headers"], json={"language": "en"})
    repeated_warning = client.post(warning_url, headers=operator["headers"], json={"language": "en"})
    assert warning.status_code == repeated_warning.status_code == 202
    assert warning.json()["id"] == repeated_warning.json()["id"]
    assert warning.json()["kind"] == "transactional"
    missing = client.post(f"/api/v1/admin/email/campaigns/welcome/users/{uuid.uuid4()}/send",
                          headers=operator["headers"], json={"language": "en"})
    assert missing.status_code == 404
    assert client.get(listing_url, headers=operator["headers"]).json()["items"]


def test_email_outbox_admin_retry_filters_and_missing_smtp_are_safe(client, db_session, register_org, monkeypatch):
    import app.api.v1.email_campaigns as api

    owner, operator = register_org(), register_org()
    _grant(db_session, operator)
    user = db_session.get(User, uuid.UUID(owner["user"]["id"]))
    failed = _outbox(db_session, user, status="failed")
    sent = _outbox(db_session, user, status="sent")
    base = "/api/v1/admin/email/outbox"
    assert client.get(base, headers=owner["headers"]).status_code == 403
    assert client.get(base, headers=operator["headers"], params={"status": "invalid"}).status_code == 422
    listing = client.get(base, headers=operator["headers"], params={
        "status": "failed", "campaign_key": "welcome", "limit": 1,
    })
    assert listing.status_code == 200 and listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == str(failed.id)

    retry_url = f"{base}/{failed.id}/retry"
    monkeypatch.setattr(api.email_delivery, "is_configured", lambda: False)
    unavailable = client.post(retry_url, headers=operator["headers"])
    assert unavailable.status_code == 503
    monkeypatch.setattr(api.email_delivery, "is_configured", lambda: True)
    kicked = []
    monkeypatch.setattr(api, "_kick_email_outbox", lambda: kicked.append(True))
    not_failed = client.post(f"{base}/{sent.id}/retry", headers=operator["headers"])
    assert not_failed.status_code == 409
    missing = client.post(f"{base}/{uuid.uuid4()}/retry", headers=operator["headers"])
    assert missing.status_code == 404
    retried = client.post(retry_url, headers=operator["headers"])
    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == "pending" and retried.json()["attempts"] == 0
    assert retried.json()["last_error"] is None and kicked == [True]


def test_one_click_unsubscribe_requires_rfc8058_form_and_renders_bilingual_page(
    client, db_session, register_org,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    user.marketing_optin_at = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.flush()
    token = email_campaign_service._unsubscribe_token(user.id)
    base = "/api/v1/email/unsubscribe"
    english = client.get(base, params={"token": token, "lang": "en"})
    persian = client.get(base, params={"token": token, "lang": "fa"})
    assert english.status_code == persian.status_code == 200
    assert 'dir="ltr"' in english.text and "Unsubscribe" in english.text
    assert 'dir="rtl"' in persian.text and "لغو اشتراک" in persian.text
    invalid = client.get(base, params={"token": "0" * 64})
    assert invalid.status_code == 400

    url = "/api/v1/email/one-click-unsubscribe"
    bad_form = client.post(url, params={"token": token}, content="List-Unsubscribe=No",
                           headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert bad_form.status_code == 400
    success = client.post(url, params={"token": token}, content="List-Unsubscribe=One-Click",
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert success.status_code == 204 and success.content == b""
    db_session.refresh(user)
    assert user.marketing_optout_at is not None
