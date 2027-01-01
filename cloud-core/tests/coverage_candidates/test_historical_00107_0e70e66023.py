"""Database contracts for lifecycle scheduling, rendering, and email delivery."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, event, select, update

from app.models.coupon import Coupon
from app.models.enums import UserStatus
from app.models.lifecycle_email import EmailOutbox
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.security import rate_limit
from app.services import email_campaign_service as campaigns
from app.services import email_delivery


ZERO_QUEUED = {'welcome': 0, 'profile_completion': 0, 'inactive_90d': 0}
ZERO_DELIVERY = {'attempted': 0, 'sent': 0, 'failed': 0, 'suppressed': 0}


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Use the no-Redis path for registration in this module."""
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def clock(monkeypatch):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(campaigns, '_now', lambda: now)
    monkeypatch.setattr(campaigns.settings, 'PUBLIC_BASE_URL', 'https://app.example.test/')
    monkeypatch.setattr(campaigns.settings, 'DASHBOARD_URL', None)
    monkeypatch.setattr(campaigns.settings, 'SUPPORT_EMAIL', 'support@example.test')
    monkeypatch.setattr(campaigns.settings, 'SECRET_KEY', 'example-test-only-signing-key-not-for-production')
    monkeypatch.setattr(campaigns.settings, 'WALLET_CURRENCY', 'USD')
    return now


@pytest.fixture
def make_user(db_session, register_org, clock):
    def create(*, language=None, **fields):
        account = register_org()
        user = db_session.get(User, UUID(account['user']['id']))
        db_session.execute(delete(EmailOutbox).where(EmailOutbox.user_id == user.id))
        db_session.execute(delete(UserPreferences).where(UserPreferences.user_id == user.id))
        if language is not None:
            db_session.add(UserPreferences(
                organization_id=user.organization_id, user_id=user.id, language=language,
            ))
        for name, value in fields.items():
            setattr(user, name, value)
        db_session.flush()
        return user

    return create


def _rows(db, user):
    return db.scalars(select(EmailOutbox).where(EmailOutbox.user_id == user.id)).all()


def _configure(db, user, key, **values):
    return campaigns.save_campaign(db, key=key, values=values, actor=user)


def _coupon(db, now, *, discount_type='percent', discount_value=15, active=True):
    coupon = Coupon(
        name='Campaign test coupon', code='TEST-' + uuid4().hex.upper(),
        discount_type=discount_type, discount_value=discount_value,
        starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=1), active=active,
    )
    db.add(coupon)
    db.flush()
    return coupon


def _outbox(db, user, now, **overrides):
    fields = dict(
        organization_id=user.organization_id, user_id=user.id, recipient=user.email,
        kind='transactional', campaign_key='test_campaign', language='en',
        subject='Test notification', text_body='Private message', html_body='<p>Private message</p>',
        headers={'Reply-To': 'reply@example.test'}, idempotency_key=f'test:{uuid4()}',
        scheduled_at=now, status='pending',
    )
    fields.update(overrides)
    row = EmailOutbox(**fields)
    db.add(row)
    db.flush()
    return row


def _ticket(db, user, now, *, language='en', user_id=None):
    ticket = SupportTicket(
        organization_id=user.organization_id, user_id=user_id or user.id,
        subject='Private ticket', language=language, last_message_at=now,
    )
    if user_id is None:
        db.add(ticket)
        db.flush()
    return ticket


def _message(db, ticket, *, body='Private reply', author_kind='platform_admin', source='dashboard'):
    message = SupportTicketMessage(
        organization_id=ticket.organization_id, ticket_id=ticket.id,
        author_kind=author_kind, source=source, body=body,
    )
    db.add(message)
    db.flush()
    return message


def test_schedule_profile_limit_cutoff_and_preference(db_session, make_user, clock):
    cutoff = clock - timedelta(minutes=60)
    older = make_user(language='fa', last_login_at=cutoff - timedelta(seconds=1), profile_completed_at=None)
    boundary = make_user(last_login_at=cutoff, profile_completed_at=None)
    recent = make_user(last_login_at=cutoff + timedelta(seconds=1), profile_completed_at=None)
    complete = make_user(last_login_at=cutoff, profile_completed_at=clock)
    _configure(db_session, older, 'profile_completion', enabled=True, delay_minutes=60)
    _configure(db_session, older, 'inactive_90d', enabled=False)

    expected = {**ZERO_QUEUED, 'profile_completion': 1}
    assert campaigns.schedule_due_lifecycle_emails(db_session, limit=1) == expected
    first, = _rows(db_session, older)
    assert (first.language, first.status, first.scheduled_at) == ('fa', 'pending', clock)
    assert first.idempotency_key == f'profile_completion:{older.id}'
    assert _rows(db_session, boundary) == []

    assert campaigns.schedule_due_lifecycle_emails(db_session, limit=1) == expected
    second, = _rows(db_session, boundary)
    assert second.language == 'en'
    assert second.recipient == boundary.email
    assert campaigns.schedule_due_lifecycle_emails(db_session) == ZERO_QUEUED
    assert _rows(db_session, recent) == _rows(db_session, complete) == []


def test_schedule_marketing_requires_active_coupon_and_tracks_login_epoch(db_session, make_user, clock):
    cutoff = clock - timedelta(days=1)
    first = make_user(language='fa', last_login_at=cutoff, marketing_optin_at=clock)
    renewed = make_user(last_login_at=cutoff, marketing_optin_at=clock, marketing_optout_at=cutoff)
    opted_out = make_user(last_login_at=cutoff, marketing_optin_at=clock, marketing_optout_at=clock)
    recent = make_user(last_login_at=cutoff + timedelta(seconds=1), marketing_optin_at=clock)
    coupon = _coupon(db_session, clock, active=False)
    _configure(db_session, first, 'profile_completion', enabled=False)
    _configure(db_session, first, 'inactive_90d', enabled=True, inactivity_days=1, coupon_code=coupon.code)

    assert campaigns.schedule_due_lifecycle_emails(db_session) == ZERO_QUEUED
    assert _rows(db_session, first) == _rows(db_session, renewed) == []
    coupon.active = True
    assert campaigns.schedule_due_lifecycle_emails(db_session) == {**ZERO_QUEUED, 'inactive_90d': 2}
    for user, language in [(first, 'fa'), (renewed, 'en')]:
        row, = _rows(db_session, user)
        assert (row.language, row.kind, row.triggered_login_at) == (language, 'marketing', cutoff)
        assert coupon.code in row.text_body
    assert _rows(db_session, opted_out) == _rows(db_session, recent) == []
    assert campaigns.schedule_due_lifecycle_emails(db_session) == ZERO_QUEUED

    campaigns.record_successful_login(db_session, first)
    assert campaigns.schedule_due_lifecycle_emails(db_session) == ZERO_QUEUED
    first_row, = _rows(db_session, first)
    # Model an older delivery and a distinct eligible login without changing wall time.
    first_row.triggered_login_at -= timedelta(days=1)
    first_row.idempotency_key += ':historical'
    first.last_login_at = cutoff
    assert campaigns.schedule_due_lifecycle_emails(db_session) == {**ZERO_QUEUED, 'inactive_90d': 1}
    rows = _rows(db_session, first)
    assert len(rows) == 2
    assert {row.triggered_login_at for row in rows} == {clock - timedelta(days=2), cutoff}
    assert campaigns.schedule_due_lifecycle_emails(db_session) == ZERO_QUEUED


@pytest.mark.parametrize('campaign_key', ['profile_completion', 'inactive_90d'])
def test_schedule_respects_existing_idempotency_key(db_session, make_user, clock, campaign_key):
    user = make_user(last_login_at=clock - timedelta(days=2), marketing_optin_at=clock, profile_completed_at=None)
    coupon = _coupon(db_session, clock)
    _configure(db_session, user, 'profile_completion', enabled=campaign_key == 'profile_completion', delay_minutes=0)
    _configure(db_session, user, 'inactive_90d', enabled=campaign_key == 'inactive_90d', inactivity_days=1, coupon_code=coupon.code)
    key = f'{campaign_key}:{user.id}'
    if campaign_key == 'inactive_90d':
        key += ':' + user.last_login_at.isoformat()
    existing = _outbox(db_session, user, clock, idempotency_key=key)

    assert campaigns.schedule_due_lifecycle_emails(db_session) == ZERO_QUEUED
    row, = _rows(db_session, user)
    assert (row.id, row.campaign_key, row.text_body) == (existing.id, 'test_campaign', 'Private message')


@pytest.mark.parametrize('case,key,language,status,detail', [
    ('invalid', 'welcome', 'de', 422, 'Unsupported email campaign or language.'),
    ('invalid', 'unknown', 'en', 422, 'Unsupported email campaign or language.'),
    ('disabled', 'welcome', 'en', 409, 'This email campaign is disabled.'),
    ('inactive', 'welcome', 'en', 409, 'Email cannot be queued for an inactive account.'),
    ('opted_out', 'inactive_90d', 'en', 403, 'The user has not consented to product update emails.'),
    ('no_url', 'inactive_90d', 'en', 503, 'Marketing email is disabled until PUBLIC_BASE_URL is configured.'),
    ('no_coupon', 'inactive_90d', 'en', 409, 'An active scheduled discount code must be configured for this campaign.'),
    ('complete', 'profile_completion', 'en', 409, "The user's profile is already marked complete."),
    ('blank_subject', 'welcome', 'en', 422, 'The campaign needs a subject and message in both supported languages.'),
    ('blank_body', 'welcome', 'en', 422, 'The campaign needs a subject and message in both supported languages.'),
])
def test_render_rejects_invalid_campaign_state(db_session, make_user, clock, monkeypatch, case, key, language, status, detail):
    user = make_user(marketing_optin_at=clock)
    if case == 'disabled':
        _configure(db_session, user, key, enabled=False)
    elif case == 'inactive':
        user.status = UserStatus.DEACTIVATED
    elif case == 'opted_out':
        user.marketing_optout_at = clock
    elif case == 'no_url':
        monkeypatch.setattr(campaigns.settings, 'PUBLIC_BASE_URL', '  ')
    elif case == 'no_coupon':
        coupon = _coupon(db_session, clock, active=False)
        _configure(db_session, user, key, coupon_code=coupon.code)
    elif case == 'complete':
        user.profile_completed_at = clock
    elif case == 'blank_subject':
        _configure(db_session, user, key, subject_en='   ')
    elif case == 'blank_body':
        _configure(db_session, user, key, body_en=' \n ')

    with pytest.raises(HTTPException) as error:
        campaigns._render_campaign(db_session, user, key, language)
    assert (error.value.status_code, error.value.detail) == (status, detail)
    assert _rows(db_session, user) == []


@pytest.mark.parametrize('discount_type,value,display', [('percent', 15, '15%'), ('fixed', 1250, 'USD 12.50')])
def test_render_localized_marketing_and_manual_idempotency(db_session, make_user, clock, discount_type, value, display):
    user = make_user(name='<Owner>', last_login_at=clock, marketing_optin_at=clock, marketing_optout_at=clock - timedelta(seconds=1))
    coupon = _coupon(db_session, clock, discount_type=discount_type, discount_value=value)
    _configure(db_session, user, 'inactive_90d', coupon_code=coupon.code)
    first = campaigns._render_campaign(db_session, user, 'inactive_90d', 'fa', manual=True)
    second = campaigns._render_campaign(db_session, user, 'inactive_90d', 'fa', manual=True)

    assert len({first.id, second.id}) == 2
    assert {row.id for row in _rows(db_session, user)} == {first.id, second.id}
    assert (first.kind, first.language, first.recipient, first.scheduled_at) == ('marketing', 'fa', user.email, clock)
    assert first.triggered_login_at == clock
    assert display in first.text_body and coupon.code in first.text_body
    assert 'https://app.example.test/dashboard' in first.text_body
    assert 'lang="fa" dir="rtl"' in first.html_body
    assert '&lt;Owner&gt;' in first.html_body and '<Owner>' not in first.html_body
    assert first.headers['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'
    prefix = '<https://app.example.test/api/v1/email/one-click-unsubscribe?token='
    header = first.headers['List-Unsubscribe']
    assert header.startswith(prefix) and header.endswith('>')
    token = header[len(prefix):-1]
    assert campaigns.verify_unsubscribe_token(token) == user.id
    assert f'/api/v1/email/unsubscribe?token={token}&lang=fa' in first.text_body


@pytest.mark.parametrize('preference,enabled', [('fa', True), (None, True), ('en', False)])
def test_successful_login_persists_timestamp_and_only_queues_first_welcome(
    db_session, make_user, clock, monkeypatch, preference, enabled,
):
    user = make_user(language=preference, last_login_at=None)
    _configure(db_session, user, 'welcome', enabled=enabled, delay_minutes=12)
    campaigns.record_successful_login(db_session, user)
    db_session.refresh(user)
    assert user.last_login_at == clock
    if enabled:
        row, = _rows(db_session, user)
        assert (row.language, row.kind, row.status) == (preference or 'en', 'transactional', 'pending')
        assert row.triggered_login_at == clock
        assert row.scheduled_at == clock + timedelta(minutes=12)
        assert campaigns._render_campaign(db_session, user, 'welcome', preference or 'en').id == row.id
        row_ids = [row.id]
    else:
        assert _rows(db_session, user) == []
        row_ids = []
        _configure(db_session, user, 'welcome', enabled=True)

    later = clock + timedelta(minutes=5)
    monkeypatch.setattr(campaigns, '_now', lambda: later)
    campaigns.record_successful_login(db_session, user)
    db_session.refresh(user)
    assert user.last_login_at == later
    assert [row.id for row in _rows(db_session, user)] == row_ids


@pytest.mark.parametrize('language,notice', [
    ('en', 'The attachment is available in the private AIOL support dashboard.'),
    ('fa', 'فایل پیوست‌شده در داشبورد خصوصی پشتیبانی AIOL در دسترس است.'),
])
def test_support_attachment_only_notification_is_localized_and_idempotent(db_session, make_user, clock, language, notice):
    user = make_user()
    ticket = _ticket(db_session, user, clock, language=language)
    message = _message(db_session, ticket, body=' \n ', author_kind='user')
    assert campaigns.enqueue_support_message(db_session, ticket=ticket, message=message) is None
    assert _rows(db_session, user) == []

    attachment = SupportTicketAttachment(
        organization_id=user.organization_id, ticket_id=ticket.id, message_id=message.id,
        filename='private-filename.txt', content_type='text/plain', byte_size=1, sha256='a' * 64,
    )
    db_session.add(attachment)
    db_session.flush()
    db_session.expire(message, ['attachments'])
    row = campaigns.enqueue_support_message(db_session, ticket=ticket, message=message)
    assert (row.kind, row.recipient, row.language, row.status) == ('support', 'support@example.test', language, 'pending')
    assert row.headers == {'Reply-To': f'support+{ticket.id}@example.test'}
    assert notice in row.text_body and notice in row.html_body
    assert attachment.filename not in row.text_body + row.html_body
    assert campaigns.enqueue_support_message(db_session, ticket=ticket, message=message).id == row.id
    inbound = _message(db_session, ticket, author_kind='user', source='email')
    assert campaigns.enqueue_support_message(db_session, ticket=ticket, message=inbound) is None
    assert [entry.id for entry in _rows(db_session, user)] == [row.id]


def test_support_notification_missing_owner_is_ignored(db_session, make_user, clock):
    user = make_user()
    ticket = _ticket(db_session, user, clock, user_id=uuid4())
    message = SupportTicketMessage(author_kind='platform_admin', body='Private reply')
    before = db_session.scalars(select(EmailOutbox.id)).all()
    assert campaigns.enqueue_support_message(db_session, ticket=ticket, message=message) is None
    assert set(db_session.scalars(select(EmailOutbox.id))) == set(before)


@pytest.mark.parametrize('status', ['pending', 'sending', 'failed', 'sent'])
def test_scrub_support_notifications_preserves_delivery_audit_and_other_messages(db_session, make_user, clock, status):
    user = make_user()
    ticket = _ticket(db_session, user, clock)
    assert campaigns.scrub_support_ticket_notifications(db_session, ticket) == 0
    target = _message(db_session, ticket)
    other = _message(db_session, ticket, body='Another reply')
    row = campaigns.enqueue_support_message(db_session, ticket=ticket, message=target)
    untouched = campaigns.enqueue_support_message(db_session, ticket=ticket, message=other)
    assert row.recipient == user.email
    row.status = status
    row.attempts = 2
    row.last_attempt_at = clock - timedelta(minutes=5)
    row.sent_at = clock if status == 'sent' else None
    row.next_attempt_at = clock + timedelta(hours=2)
    row.locked_until = clock + timedelta(minutes=2)
    key = row.idempotency_key

    assert campaigns.scrub_support_ticket_notifications(db_session, ticket, message_id=target.id) == 1
    db_session.refresh(row)
    db_session.refresh(untouched)
    assert row.status == ('sent' if status == 'sent' else 'suppressed')
    assert row.organization_id is row.user_id is row.html_body is None
    assert row.next_attempt_at is row.locked_until is None
    assert row.recipient == 'deleted@redacted.invalid'
    assert row.subject == '[Deleted support conversation]'
    assert row.text_body == '[Notification content removed after conversation deletion.]'
    assert row.headers == {}
    assert row.last_error == 'Support conversation deleted; notification content purged.'
    assert (row.idempotency_key, row.attempts, row.last_attempt_at) == (key, 2, clock - timedelta(minutes=5))
    assert row.sent_at == (clock if status == 'sent' else None)
    assert untouched.status == 'pending' and 'Another reply' in untouched.text_body
    assert campaigns.scrub_support_ticket_notifications(db_session, ticket) == 1
    db_session.refresh(untouched)
    assert (untouched.status, untouched.recipient) == ('suppressed', 'deleted@redacted.invalid')
    assert campaigns.scrub_support_ticket_notifications(db_session, ticket) == 0


def test_outbox_respects_configuration_due_times_and_expired_lease(db_session, make_user, clock, monkeypatch):
    user = make_user()
    future = clock + timedelta(seconds=1)
    scheduled = _outbox(db_session, user, clock, scheduled_at=future)
    backoff = _outbox(db_session, user, clock, next_attempt_at=future)
    leased = _outbox(db_session, user, clock, status='sending', attempts=1, locked_until=future)
    reclaimed = _outbox(db_session, user, clock, status='sending', attempts=1, locked_until=clock)
    calls = []

    def send(**snapshot):
        db_session.refresh(reclaimed)
        assert (reclaimed.status, reclaimed.attempts) == ('sending', 2)
        assert reclaimed.locked_until == clock + timedelta(minutes=5)
        calls.append(snapshot)

    monkeypatch.setattr(email_delivery, 'send', send)
    monkeypatch.setattr(email_delivery, 'is_configured', lambda: False)
    assert campaigns.process_email_outbox(db_session) == ZERO_DELIVERY
    db_session.refresh(reclaimed)
    assert (reclaimed.status, reclaimed.attempts, reclaimed.locked_until) == ('sending', 1, clock)
    assert calls == []

    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    assert campaigns.process_email_outbox(db_session, limit=0) == {**ZERO_DELIVERY, 'attempted': 1, 'sent': 1}
    assert calls == [dict(to=user.email, subject=reclaimed.subject, body=reclaimed.text_body,
                          html_body=reclaimed.html_body, headers=reclaimed.headers)]
    db_session.refresh(reclaimed)
    assert (reclaimed.status, reclaimed.sent_at, reclaimed.last_attempt_at) == ('sent', clock, clock)
    assert reclaimed.locked_until is reclaimed.last_error is None
    assert campaigns.process_email_outbox(db_session) == ZERO_DELIVERY
    for row, status, attempts in [(scheduled, 'pending', 0), (backoff, 'pending', 0), (leased, 'sending', 1)]:
        db_session.refresh(row)
        assert (row.status, row.attempts) == (status, attempts)


@pytest.mark.parametrize('kind,remaining', [('valid', True), ('missing', False), ('malformed', False)])
def test_outbox_revalidates_support_ticket_before_sending(db_session, make_user, clock, monkeypatch, kind, remaining):
    user = make_user()
    ticket = _ticket(db_session, user, clock)
    message = _message(db_session, ticket, author_kind='user')
    row = campaigns.enqueue_support_message(db_session, ticket=ticket, message=message)
    row.recipient = row.recipient.upper()
    if kind == 'missing':
        db_session.delete(ticket)
    elif kind == 'malformed':
        row.idempotency_key = f'support:not-a-uuid:{message.id}'
    calls = []
    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', lambda **payload: calls.append(payload))

    expected = {**ZERO_DELIVERY, 'attempted': 1, 'sent': 1} if remaining else {**ZERO_DELIVERY, 'suppressed': 1}
    assert campaigns.process_email_outbox(db_session) == expected
    db_session.refresh(row)
    assert row.attempts == 1 and row.locked_until is None
    if remaining:
        assert row.status == 'sent' and row.sent_at == clock
        assert len(calls) == 1 and calls[0]['to'] == 'SUPPORT@EXAMPLE.TEST'
        assert message.body in calls[0]['body']
    else:
        assert calls == []
        assert row.status == 'suppressed' and row.recipient == 'deleted@redacted.invalid'
        assert row.organization_id is row.user_id is row.html_body is None
        assert row.headers == {}
        assert 'Private reply' not in row.text_body
        assert row.last_error == 'Support conversation no longer exists.'


@pytest.mark.parametrize('reason', ['optout', 'new_login', 'no_url', 'inactive', 'recipient'])
def test_outbox_suppresses_stale_eligibility_without_attempt(db_session, make_user, clock, monkeypatch, reason):
    user = make_user(last_login_at=clock, marketing_optin_at=clock)
    if reason in {'optout', 'new_login', 'no_url'}:
        row = _outbox(db_session, user, clock, kind='marketing', triggered_login_at=clock)
        expected = 'Marketing consent, login eligibility, or public unsubscribe URL is no longer valid.'
        if reason == 'optout':
            user.marketing_optout_at = clock
        elif reason == 'new_login':
            user.last_login_at = clock + timedelta(seconds=1)
        else:
            monkeypatch.setattr(campaigns.settings, 'PUBLIC_BASE_URL', None)
    else:
        row = _outbox(db_session, user, clock)
        if reason == 'inactive':
            user.status = UserStatus.DEACTIVATED
            expected = 'Account is not active.'
        else:
            row.recipient = 'old-address@example.test'
            expected = 'The recipient no longer matches an allowed account or support address.'
    calls = []
    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', lambda **payload: calls.append(payload))
    assert campaigns.process_email_outbox(db_session) == {**ZERO_DELIVERY, 'suppressed': 1}
    db_session.refresh(row)
    assert (row.status, row.attempts, row.last_error) == ('suppressed', 0, expected)
    assert row.last_attempt_at is row.sent_at is None
    assert calls == []


@pytest.mark.parametrize('error,attempts,expected', [
    (email_delivery.DeliveryNotConfigured('SMTP offline'), 0, 'SMTP offline'),
    (email_delivery.DeliveryFailed(''), 0, 'Email delivery failed.'),
    (email_delivery.DeliveryFailed('x' * 600), 9, 'x' * 500),
    (RuntimeError('sensitive provider detail'), 0, 'RuntimeError'),
])
def test_outbox_records_retry_or_exhaustion(db_session, make_user, clock, monkeypatch, error, attempts, expected):
    row = _outbox(db_session, make_user(), clock, attempts=attempts)
    calls = []

    def send(**payload):
        calls.append(payload)
        raise error

    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', send)
    assert campaigns.process_email_outbox(db_session) == {**ZERO_DELIVERY, 'attempted': 1, 'failed': 1}
    db_session.refresh(row)
    assert (row.attempts, row.last_attempt_at, row.last_error) == (attempts + 1, clock, expected)
    assert row.sent_at is row.locked_until is None
    if attempts == 9:
        assert (row.status, row.next_attempt_at) == ('failed', None)
    else:
        assert (row.status, row.next_attempt_at) == ('pending', clock + timedelta(hours=2))
    assert campaigns.process_email_outbox(db_session) == ZERO_DELIVERY
    assert len(calls) == 1


@pytest.mark.parametrize('fails', [False, True])
def test_outbox_counts_delivery_result_if_row_disappears_during_send(db_session, make_user, clock, monkeypatch, fails):
    row = _outbox(db_session, make_user(), clock)
    row_id = row.id
    calls = []

    def send(**payload):
        calls.append(payload)
        db_session.delete(db_session.get(EmailOutbox, row_id))
        db_session.commit()
        if fails:
            raise email_delivery.DeliveryFailed('provider timeout')

    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', send)
    outcome = 'failed' if fails else 'sent'
    assert campaigns.process_email_outbox(db_session, limit=1) == {**ZERO_DELIVERY, 'attempted': 1, outcome: 1}
    assert len(calls) == 1 and calls[0]['body'] == 'Private message'
    assert db_session.get(EmailOutbox, row_id) is None


@pytest.mark.parametrize('kind', ['marketing', 'unlinked_transactional'])
def test_outbox_delivers_eligible_marketing_and_unlinked_transactional_mail(db_session, make_user, clock, monkeypatch, kind):
    login = clock - timedelta(days=90)
    user = make_user(last_login_at=login, marketing_optin_at=clock, marketing_optout_at=login)
    if kind == 'marketing':
        row = _outbox(db_session, user, clock, kind='marketing', triggered_login_at=login)
    else:
        row = _outbox(db_session, user, clock, user_id=None, recipient='notifications@example.test')
    expected_payload = dict(to=row.recipient, subject=row.subject, body=row.text_body,
                            html_body=row.html_body, headers=row.headers)
    calls = []
    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', lambda **payload: calls.append(payload))

    assert campaigns.process_email_outbox(db_session, limit=1) == {**ZERO_DELIVERY, 'attempted': 1, 'sent': 1}
    db_session.refresh(row)
    assert calls == [expected_payload]
    assert (row.status, row.attempts, row.last_attempt_at, row.sent_at) == ('sent', 1, clock, clock)
    assert row.last_error is row.locked_until is None


@pytest.mark.parametrize('change', ['deleted', 'suppressed'])
def test_outbox_drops_support_snapshot_if_claim_is_invalidated(db_session, make_user, clock, monkeypatch, change):
    user = make_user()
    ticket = _ticket(db_session, user, clock)
    message = _message(db_session, ticket)
    row = campaigns.enqueue_support_message(db_session, ticket=ticket, message=message)
    row_id, ticket_id = row.id, ticket.id
    reason = 'Notification canceled after the claim.'
    table = EmailOutbox.__table__
    target = table.c.id == row_id
    mutation = (
        delete(table).where(target) if change == 'deleted'
        else update(table).where(target).values(status='suppressed', locked_until=None, last_error=reason)
    )
    calls = []
    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', lambda **payload: calls.append(payload))

    def invalidate_claim(session, flush_context):
        # Apply the persisted state change once the actual claim has been flushed.
        assert (row.status, row.attempts, row.locked_until) == ('sending', 1, clock + timedelta(minutes=5))
        assert session.connection().execute(mutation).rowcount == 1

    event.listen(db_session, 'after_flush_postexec', invalidate_claim, once=True)
    try:
        result = campaigns.process_email_outbox(db_session, limit=1)
    finally:
        event.remove(db_session, 'after_flush_postexec', invalidate_claim)

    assert result == {**ZERO_DELIVERY, 'suppressed': 1}
    assert calls == []
    assert db_session.get(SupportTicket, ticket_id) is not None
    current = db_session.get(EmailOutbox, row_id)
    if change == 'deleted':
        assert current is None
    else:
        assert (current.status, current.last_error, current.recipient) == ('suppressed', reason, user.email)
        assert (current.attempts, current.last_attempt_at) == (1, clock)
        assert current.locked_until is current.sent_at is None
