'''Database contracts for lifecycle scheduling, rendering, and email delivery.'''

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.models.coupon import Coupon
from app.models.enums import UserStatus
from app.models.lifecycle_email import EmailOutbox
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.services import email_campaign_service as campaigns
from app.services import email_delivery


ZERO_QUEUED = {'welcome': 0, 'profile_completion': 0, 'inactive_90d': 0}
ZERO_DELIVERY = {'attempted': 0, 'sent': 0, 'failed': 0, 'suppressed': 0}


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
    first_row.triggered_login_at = cutoff - timedelta(days=1)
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
