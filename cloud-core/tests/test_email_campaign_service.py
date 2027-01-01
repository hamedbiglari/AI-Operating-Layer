"""Consent-safe localized campaigns and durable email delivery outcomes."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.models.coupon import Coupon
from app.models.enums import UserStatus
from app.models.lifecycle_email import EmailCampaign, EmailOutbox
from app.models.support_ticket import SupportTicket, SupportTicketMessage
from app.models.user import User
from app.services import email_campaign_service as campaigns
from app.services import email_delivery


def _outbox(db, user, *, kind="transactional", recipient=None, status="pending", attempts=0,
            idempotency_key=None, triggered_login_at=None, body="queued email", locked_until=None):
    row = EmailOutbox(
        organization_id=user.organization_id, user_id=user.id,
        recipient=recipient or user.email, kind=kind, campaign_key="test_campaign", language="en",
        subject="AIOL test message", text_body=body, html_body=None, headers={},
        idempotency_key=idempotency_key or f"test:{uuid.uuid4()}", triggered_login_at=triggered_login_at,
        status=status, scheduled_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        attempts=attempts, locked_until=locked_until,
    )
    db.add(row)
    db.flush()
    return row


def test_campaign_defaults_save_html_escaping_and_unsubscribe_integrity(db_session, register_org, monkeypatch):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    values = campaigns.list_campaigns(db_session)
    assert [row["campaign_key"] for row in values] == [
        "welcome", "profile_completion", "inactive_90d", "account_deletion_warning",
    ]
    assert values[-1]["enabled"] is False
    saved = campaigns.save_campaign(
        db_session, key="welcome", values={"subject_en": "Hello $name", "unknown": "ignored"}, actor=user,
    )
    assert saved.subject_en == "Hello $name" and saved.updated_by_user_id == user.id
    with pytest.raises(HTTPException) as missing:
        campaigns.save_campaign(db_session, key="unknown", values={}, actor=user)
    assert missing.value.status_code == 404

    token = campaigns._unsubscribe_token(user.id)
    assert campaigns.verify_unsubscribe_token(token) == user.id
    for bad in (token + "x", "not-a-token", "@@." + "0" * 64):
        with pytest.raises(HTTPException) as rejected:
            campaigns.verify_unsubscribe_token(bad)
        assert rejected.value.status_code == 400

    html = campaigns._html_message(
        language="fa", subject="<unsafe title>", body="<script>alert(1)</script>\n&amp;",
        dashboard_url='https://aiol.example/?q="x"', unsubscribe_url="https://aiol.example/unsubscribe",
    )
    assert 'dir="rtl"' in html and "&lt;unsafe title&gt;" in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "&amp;amp;" in html
    assert "&quot;x&quot;" in html and "لغو دریافت ایمیل‌های محصول" in html


def test_account_deletion_warning_requires_enablement_and_deduplicates_manual_retry(
    db_session, register_org,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    with pytest.raises(HTTPException) as disabled:
        campaigns.enqueue_manual_campaign(
            db_session, user=user, key="account_deletion_warning", language="en",
        )
    assert disabled.value.status_code == 409

    campaigns.save_campaign(
        db_session, key="account_deletion_warning", values={"enabled": True}, actor=user,
    )
    first = campaigns.enqueue_manual_campaign(
        db_session, user=user, key="account_deletion_warning", language="en",
    )
    repeated = campaigns.enqueue_manual_campaign(
        db_session, user=user, key="account_deletion_warning", language="en",
    )
    assert first.id == repeated.id
    assert first.kind == "transactional"
    assert "No deletion has been performed" in first.text_body
    assert db_session.scalars(select(EmailOutbox).where(
        EmailOutbox.idempotency_key == first.idempotency_key,
    )).all() == [first]
    assert user.deleted_at is None


def test_manual_and_login_campaigns_enforce_account_and_template_state(db_session, register_org, monkeypatch):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    monkeypatch.setattr(campaigns.settings, "PUBLIC_BASE_URL", "https://aiol.example")
    monkeypatch.setattr(campaigns.settings, "DASHBOARD_URL", "https://dashboard.example")
    # An upgraded installation can intentionally retain a disabled or customized welcome template.
    # Check the persisted state before exercising the default template inside the rollback fixture.
    saved = db_session.scalar(select(EmailCampaign).where(EmailCampaign.campaign_key == "welcome"))
    if saved is not None and not saved.enabled:
        with pytest.raises(HTTPException) as retained:
            campaigns.enqueue_manual_campaign(db_session, user=user, key="welcome", language="fa")
        assert retained.value.status_code == 409
    campaigns.save_campaign(db_session, key="welcome", values=dict(campaigns._DEFAULTS["welcome"]), actor=user)
    welcome = campaigns.enqueue_manual_campaign(db_session, user=user, key="welcome", language="fa")
    assert welcome.kind == "transactional" and welcome.language == "fa"
    assert "dashboard.example" in welcome.text_body and "سلام" in welcome.text_body
    assert campaigns.enqueue_manual_campaign(db_session, user=user, key="welcome", language="en").id != welcome.id

    with pytest.raises(HTTPException) as bad_language:
        campaigns.enqueue_manual_campaign(db_session, user=user, key="welcome", language="de")
    assert bad_language.value.status_code == 422
    campaigns.save_campaign(db_session, key="welcome", values={"enabled": False}, actor=user)
    with pytest.raises(HTTPException) as disabled:
        campaigns.enqueue_manual_campaign(db_session, user=user, key="welcome", language="en")
    assert disabled.value.status_code == 409
    campaigns.save_campaign(db_session, key="welcome", values={"enabled": True}, actor=user)

    campaigns.record_successful_login(db_session, user)
    first_login_at = user.last_login_at
    campaigns.record_successful_login(db_session, user)
    assert user.last_login_at >= first_login_at
    assert db_session.scalar(select(EmailOutbox).where(
        EmailOutbox.campaign_key == "welcome", EmailOutbox.user_id == user.id,
    )) is not None
    with pytest.raises(HTTPException) as invalid_key:
        campaigns.enqueue_manual_campaign(db_session, user=user, key="not-supported", language="en")
    assert invalid_key.value.status_code == 422


def test_marketing_campaign_requires_optin_coupon_and_eligibility(db_session, register_org, monkeypatch):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    monkeypatch.setattr(campaigns.settings, "PUBLIC_BASE_URL", "https://aiol.example")
    monkeypatch.setattr(campaigns.coupon_service, "campaign_coupon_available", lambda *_args: True)
    monkeypatch.setattr(campaigns.coupon_service, "current_coupon", lambda *_args: SimpleNamespace(
        discount_type="percent", discount_value=15,
    ))
    campaigns.save_campaign(
        db_session, key="inactive_90d", values={"coupon_code": "WELCOME15"}, actor=user,
    )
    with pytest.raises(HTTPException) as no_consent:
        campaigns.enqueue_manual_campaign(db_session, user=user, key="inactive_90d", language="en")
    assert no_consent.value.status_code == 403
    user.marketing_optin_at = datetime.now(timezone.utc) - timedelta(days=100)
    user.marketing_optout_at = user.marketing_optin_at + timedelta(seconds=1)
    with pytest.raises(HTTPException) as opted_out:
        campaigns.enqueue_manual_campaign(db_session, user=user, key="inactive_90d", language="en")
    assert opted_out.value.status_code == 403
    user.marketing_optout_at = None
    user.last_login_at = datetime.now(timezone.utc) - timedelta(days=100)
    row = campaigns.enqueue_manual_campaign(db_session, user=user, key="inactive_90d", language="fa")
    assert row.kind == "marketing" and "15%" in row.text_body
    assert row.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert campaigns.verify_unsubscribe_token(row.headers["List-Unsubscribe"].split("token=")[1].split(">", 1)[0]) == user.id
    # An administrator can deliberately send the inactive-user template; consent remains mandatory.
    user.last_login_at = datetime.now(timezone.utc)
    manual = campaigns.enqueue_manual_campaign(db_session, user=user, key="inactive_90d", language="en")
    assert manual.kind == "marketing" and manual.language == "en"


def test_scheduled_reactivation_enforces_cutoff_and_opt_out(db_session, register_org, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(campaigns, "_now", lambda: now)
    monkeypatch.setattr(campaigns.settings, "PUBLIC_BASE_URL", "https://aiol.example")
    eligible, recent, never, opted_out = [
        db_session.get(User, uuid.UUID(register_org()["user"]["id"])) for _ in range(4)
    ]
    for user in (eligible, recent, never, opted_out):
        user.marketing_optin_at = now - timedelta(days=100)
    eligible.last_login_at = now - timedelta(days=90)
    recent.last_login_at = eligible.last_login_at + timedelta(seconds=1)
    never.last_login_at = None
    opted_out.last_login_at = now - timedelta(days=100)
    opted_out.marketing_optout_at = now - timedelta(days=1)
    db_session.add(Coupon(code="REACTIVATE90", name="Reactivation", discount_type="percent",
                          discount_value=15, starts_at=now - timedelta(days=1)))
    db_session.flush()
    campaigns.save_campaign(db_session, key="inactive_90d",
                            values={"coupon_code": "REACTIVATE90", "inactivity_days": 90}, actor=eligible)
    # Recheck at the queue boundary even when a caller passes stale candidates.
    for rejected in (recent, never):
        with pytest.raises(HTTPException) as exc:
            campaigns._render_campaign(db_session, rejected, "inactive_90d", "en")
        assert exc.value.status_code == 409
        assert exc.value.detail == "The user has not been inactive for the campaign period."
    assert campaigns.schedule_due_lifecycle_emails(db_session)["inactive_90d"] == 1
    [message] = db_session.scalars(select(EmailOutbox).where(EmailOutbox.campaign_key == "inactive_90d")).all()
    assert message.user_id == eligible.id and message.triggered_login_at == eligible.last_login_at
    assert "REACTIVATE90" in message.text_body
    assert campaigns.schedule_due_lifecycle_emails(db_session)["inactive_90d"] == 0


def test_support_notification_routing_idempotency_and_deletion_scrubbing(db_session, register_org, monkeypatch):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    monkeypatch.setattr(campaigns.settings, "SUPPORT_EMAIL", "support@example.dev")
    ticket = SupportTicket(
        organization_id=user.organization_id, user_id=user.id, subject="Mailbox routing", category="technical",
        priority="normal", status="waiting_on_admin", language="fa", last_message_at=datetime.now(timezone.utc),
    )
    db_session.add(ticket)
    db_session.flush()
    from_user = SupportTicketMessage(
        organization_id=user.organization_id, ticket_id=ticket.id, author_user_id=user.id,
        author_kind="user", source="dashboard", body="Customer reply",
    )
    from_email = SupportTicketMessage(
        organization_id=user.organization_id, ticket_id=ticket.id, author_user_id=user.id,
        author_kind="user", source="email", body="Already delivered by mail",
    )
    from_admin = SupportTicketMessage(
        organization_id=user.organization_id, ticket_id=ticket.id, author_kind="platform_admin",
        source="dashboard", body="Support response",
    )
    db_session.add_all([from_user, from_email, from_admin])
    db_session.flush()
    admin_notice = campaigns.enqueue_support_message(db_session, ticket=ticket, message=from_user)
    assert admin_notice.recipient == "support@example.dev" and "پاسخ داد" in admin_notice.text_body
    assert admin_notice.headers["Reply-To"] == f"support+{ticket.id}@example.dev"
    assert campaigns.enqueue_support_message(db_session, ticket=ticket, message=from_user).id == admin_notice.id
    assert campaigns.enqueue_support_message(db_session, ticket=ticket, message=from_email) is None
    user_notice = campaigns.enqueue_support_message(db_session, ticket=ticket, message=from_admin)
    assert user_notice.recipient == user.email and "تیم پشتیبانی" in user_notice.text_body
    assert campaigns.scrub_support_ticket_notifications(db_session, ticket) == 2
    db_session.refresh(admin_notice)
    assert admin_notice.status == "suppressed" and admin_notice.recipient == "deleted@redacted.invalid"
    assert admin_notice.text_body == "[Notification content removed after conversation deletion.]"
    assert campaigns.scrub_support_ticket_notifications(db_session, ticket, message_id=from_email.id) == 0


@pytest.fixture
def reserve_existing_outbox(db_engine):
    """A separate worker owns mail from earlier committed tests during these queue-wide assertions."""
    with db_engine.connect() as connection:
        connection.execute(select(EmailOutbox.id).where(
            EmailOutbox.status.in_(("pending", "sending"))
        ).with_for_update(skip_locked=True)).all()
        try:
            yield
        finally:
            connection.rollback()


@pytest.mark.usefixtures("reserve_existing_outbox")
def test_outbox_preserves_pending_until_configured_then_suppresses_and_retries_safely(
    db_session, register_org, monkeypatch,
):
    first, second, third = register_org(), register_org(), register_org()
    organizations = [uuid.UUID(item["organization"]["id"]) for item in (first, second, third)]
    db_session.execute(delete(EmailOutbox).where(EmailOutbox.organization_id.in_(organizations)))
    active = db_session.get(User, uuid.UUID(first["user"]["id"]))
    opted_out = db_session.get(User, uuid.UUID(second["user"]["id"]))
    inactive = db_session.get(User, uuid.UUID(third["user"]["id"]))
    now = datetime.now(timezone.utc)
    opted_out.marketing_optin_at = now - timedelta(days=3)
    opted_out.marketing_optout_at = now - timedelta(days=1)
    inactive.status = UserStatus.DEACTIVATED
    transactional = _outbox(db_session, active, body="success")
    marketing = _outbox(db_session, opted_out, kind="marketing", triggered_login_at=opted_out.last_login_at)
    inactive_row = _outbox(db_session, inactive)
    wrong_recipient = _outbox(db_session, active, recipient="attacker@example.net")

    monkeypatch.setattr(email_delivery, "is_configured", lambda: False)
    assert campaigns.process_email_outbox(db_session) == {"attempted": 0, "sent": 0, "failed": 0, "suppressed": 0}
    db_session.refresh(transactional)
    assert transactional.status == "pending" and transactional.attempts == 0

    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    delivered = []

    def fake_send(**message):
        if message["body"] == "temporary failure":
            raise email_delivery.DeliveryFailed("provider timeout")
        delivered.append(message)

    monkeypatch.setattr(email_delivery, "send", fake_send)
    transient = _outbox(db_session, active, body="temporary failure", attempts=0)
    exhausted = _outbox(db_session, active, body="temporary failure", attempts=9)
    result = campaigns.process_email_outbox(db_session, limit=10)
    assert result == {"attempted": 3, "sent": 1, "failed": 2, "suppressed": 3}
    for row in (marketing, inactive_row, wrong_recipient):
        db_session.refresh(row)
        assert row.status == "suppressed" and row.attempts == 0
    db_session.refresh(transactional)
    assert transactional.status == "sent" and transactional.sent_at is not None
    db_session.refresh(transient)
    db_session.refresh(exhausted)
    assert transient.status == "pending" and transient.next_attempt_at is not None
    assert exhausted.status == "failed" and exhausted.attempts == 10
    assert delivered[0]["to"] == active.email and delivered[0]["body"] == "success"


@pytest.mark.usefixtures("reserve_existing_outbox")
def test_outbox_suppresses_deleted_support_threads_and_delivery_exceptions(db_session, register_org, monkeypatch):
    account = register_org()
    db_session.execute(delete(EmailOutbox).where(
        EmailOutbox.organization_id == uuid.UUID(account["organization"]["id"]),
    ))
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    now = datetime.now(timezone.utc)
    missing_thread = _outbox(
        db_session, user, kind="support", idempotency_key=f"support:{uuid.uuid4()}:{uuid.uuid4()}",
    )
    row = _outbox(db_session, user, body="unconfigured")
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(email_delivery, "send", lambda **_kwargs: (_ for _ in ()).throw(
        email_delivery.DeliveryNotConfigured("SMTP is not configured"),
    ))
    result = campaigns.process_email_outbox(db_session, limit=5)
    assert result == {"attempted": 1, "sent": 0, "failed": 1, "suppressed": 1}
    db_session.refresh(missing_thread)
    db_session.refresh(row)
    assert missing_thread.status == "suppressed" and missing_thread.recipient == "deleted@redacted.invalid"
    assert row.status == "pending" and row.last_error == "SMTP is not configured"


@pytest.mark.parametrize(("language", "subject", "body", "detail"), [
    ("ar", "Update", "Hello", "Unsupported email language."),
    ("en", " ", "Hello", "A non-empty, single-line subject and message are required."),
    ("fa", "Update", " \t", "A non-empty, single-line subject and message are required."),
    ("en", "Update\rBcc: hidden@example.org", "Hello", "A non-empty, single-line subject and message are required."),
    ("en", "Update\nBcc: hidden@example.org", "Hello", "A non-empty, single-line subject and message are required."),
])
def test_direct_message_validation_before_queueing(language, subject, body, detail):
    from sqlalchemy.orm import Session

    with Session() as session:
        with pytest.raises(HTTPException) as exc:
            campaigns.enqueue_admin_message(
                session, user=User(id=uuid.uuid4()), request_id=uuid.uuid4(),
                subject=subject, body=body, language=language,
            )
        assert exc.value.status_code == 422 and exc.value.detail == detail
        assert not session.new


def test_missing_login_account_cannot_generate_welcome_mail(db_session):
    absent = User(id=uuid.uuid4())
    campaigns.record_successful_login(db_session, absent)
    assert absent.last_login_at is None
    assert db_session.scalar(select(EmailOutbox.id).where(EmailOutbox.user_id == absent.id)) is None
