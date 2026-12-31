"""Database regression tests for wallet renewal and notification delivery."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.enums import UserStatus
from app.models.user import User
from app.models.wallet_finance import WalletFinanceRequest, WalletNotification, WalletRenewalPlan
from app.services import email_delivery, wallet_finance_service
from app.workers import tasks


@pytest.fixture(autouse=True)
def worker_database(db_session, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(db_session, 'close', lambda: None)
        patch.setattr(tasks, 'SessionLocal', lambda: db_session)
        yield db_session


@pytest.fixture
def owner(db_session, register_org):
    account = register_org()
    return db_session.get(User, UUID(account['user']['id']))


def _now():
    return datetime.now(timezone.utc)


def _renewal_plan(user, due):
    return WalletRenewalPlan(
        organization_id=user.organization_id, user_id=user.id, amount_cents=2500,
        currency='USD', renewal_day=15, notice_days=5, enabled=True, next_due_at=due,
    )


def test_wallet_renewal_creates_reference_and_delivers_only_once(db_session, owner, monkeypatch):
    db_session.add(_renewal_plan(owner, _now() + timedelta(days=1)))
    db_session.commit()
    send = Mock()
    monkeypatch.setattr(email_delivery, 'send', send)

    assert tasks.process_wallet_renewals_and_notifications.run(limit=0) == {
        'renewal_scopes_checked': 1, 'renewal_requests_ready': 1, 'renewal_errors': 0,
        'email_attempted': 1, 'email_sent': 1, 'email_failed': 0,
    }
    request = db_session.scalars(select(WalletFinanceRequest).where(
        WalletFinanceRequest.organization_id == owner.organization_id,
    )).one()
    notice = db_session.scalars(select(WalletNotification).where(
        WalletNotification.finance_request_id == request.id,
    )).one()
    assert request.request_type == 'renewal' and request.amount_cents == 2500
    assert notice.email_sent_at is not None and notice.email_attempts == 1
    assert notice.email_error is None
    send.assert_called_once_with(
        to=owner.email, subject=f'AIOL wallet — {notice.title}',
        body=f'{notice.title}\n\n{notice.body}\n\nReference: {request.public_reference}'
             '\n\nSign in to your AIOL account to review this wallet notice.',
    )

    repeated = tasks.process_wallet_renewals_and_notifications.run()
    assert repeated['renewal_errors'] == repeated['email_attempted'] == 0
    assert db_session.scalars(select(WalletFinanceRequest.id).where(
        WalletFinanceRequest.organization_id == owner.organization_id,
    )).all() == [request.id]
    send.assert_called_once()


def test_wallet_filters_plans_and_records_real_renewal_conflict(db_session, owner, register_org, monkeypatch):
    other = db_session.get(User, UUID(register_org()['user']['id']))
    now = _now()
    due = _renewal_plan(owner, now + timedelta(days=1))
    far = _renewal_plan(other, now + timedelta(days=45))
    db_session.add_all([due, far])
    db_session.commit()
    wallet_finance_service.check_renewal_notice(
        db_session, organization_id=owner.organization_id, user_id=owner.id,
    )
    due.amount_cents = 4000
    db_session.commit()
    send = Mock()
    monkeypatch.setattr(email_delivery, 'send', send)

    assert tasks.process_wallet_renewals_and_notifications.run() == {
        'renewal_scopes_checked': 1, 'renewal_requests_ready': 0, 'renewal_errors': 1,
        'email_attempted': 1, 'email_sent': 1, 'email_failed': 0,
    }
    request = db_session.scalars(select(WalletFinanceRequest)).one()
    assert request.organization_id == owner.organization_id and request.amount_cents == 2500
    send.assert_called_once()


def test_wallet_email_failures_and_six_hour_retry_window(db_session, owner, register_org, monkeypatch):
    inactive = db_session.get(User, UUID(register_org()['user']['id']))
    inactive.status = UserStatus.DEACTIVATED
    now = _now()
    rows = {}
    for title, recipient, age in [
        ('sent', owner, None), ('unconfigured', owner, None), ('failed', owner, None),
        ('unexpected', owner, None), ('inactive', inactive, None), ('recent', owner, 5),
        ('retry', owner, 7),
    ]:
        row = WalletNotification(
            organization_id=recipient.organization_id, user_id=recipient.id,
            notification_type='renewal_due', title=title, body='Wallet action ready.',
            idempotency_key=f'worker:{uuid4()}', email_attempts=1 if age else 0,
            email_last_attempt_at=now - timedelta(hours=age) if age else None,
        )
        rows[title] = row
        db_session.add(row)
    db_session.commit()
    failures = {
        'unconfigured': email_delivery.DeliveryNotConfigured('SMTP unavailable'),
        'failed': email_delivery.DeliveryFailed(''),
        'unexpected': RuntimeError('transport failure'),
    }

    def deliver(*, to, subject, body):
        assert to == owner.email
        assert 'Reference:' not in body
        title = subject.removeprefix('AIOL wallet — ')
        if title in failures:
            raise failures[title]

    send = Mock(side_effect=deliver)
    monkeypatch.setattr(email_delivery, 'send', send)
    assert tasks.process_wallet_renewals_and_notifications.run() == {
        'renewal_scopes_checked': 0, 'renewal_requests_ready': 0, 'renewal_errors': 0,
        'email_attempted': 6, 'email_sent': 2, 'email_failed': 4,
    }
    db_session.expire_all()
    assert send.call_count == 5
    assert rows['sent'].email_sent_at is not None
    assert rows['retry'].email_sent_at is not None and rows['retry'].email_attempts == 2
    assert rows['recent'].email_attempts == 1 and rows['recent'].email_sent_at is None
    for title, error in {
        'inactive': 'Account is not active.', 'unconfigured': 'SMTP unavailable',
        'failed': 'Email delivery failed.', 'unexpected': 'RuntimeError',
    }.items():
        assert rows[title].email_attempts == 1
        assert rows[title].email_sent_at is None
        assert rows[title].email_last_attempt_at >= now
        assert rows[title].email_error == error
    assert tasks.process_wallet_renewals_and_notifications.run()['email_attempted'] == 0
    assert send.call_count == 5


def test_wallet_delivers_unreferenced_email_when_linked_request_lookup_misses(
    db_session, owner, monkeypatch,
):
    plan = _renewal_plan(owner, _now() + timedelta(days=1))
    db_session.add(plan)
    db_session.flush()
    wallet_finance_service.check_renewal_notice(
        db_session, organization_id=owner.organization_id, user_id=owner.id,
    )
    request = db_session.scalars(select(WalletFinanceRequest).where(
        WalletFinanceRequest.organization_id == owner.organization_id,
    )).one()
    request_id = request.id
    notice = db_session.scalars(select(WalletNotification).where(
        WalletNotification.finance_request_id == request_id,
    )).one()
    plan.enabled = False
    db_session.commit()

    # The foreign key uses ON DELETE SET NULL. Simulate a lookup miss for
    # this request while exercising real notification queries and commits.
    real_get = db_session.get
    missing_lookup = Mock(return_value=None)

    def get(entity, ident, *args, **kwargs):
        if entity is WalletFinanceRequest and ident == request_id:
            return missing_lookup(entity, ident)
        return real_get(entity, ident, *args, **kwargs)

    send = Mock()
    with monkeypatch.context() as patch:
        patch.setattr(db_session, 'get', get)
        patch.setattr(email_delivery, 'send', send)
        assert tasks.process_wallet_renewals_and_notifications.run(limit=1) == {
            'renewal_scopes_checked': 0, 'renewal_requests_ready': 0, 'renewal_errors': 0,
            'email_attempted': 1, 'email_sent': 1, 'email_failed': 0,
        }
        assert tasks.process_wallet_renewals_and_notifications.run(limit=1)['email_attempted'] == 0

    missing_lookup.assert_called_once_with(WalletFinanceRequest, request_id)
    db_session.refresh(notice)
    assert notice.finance_request_id == request_id
    assert notice.email_attempts == 1
    assert notice.email_last_attempt_at is not None
    assert notice.email_sent_at >= notice.email_last_attempt_at
    assert notice.email_error is None
    send.assert_called_once_with(
        to=owner.email, subject=f'AIOL wallet — {notice.title}',
        body=f'{notice.title}\n\n{notice.body}'
             '\n\nSign in to your AIOL account to review this wallet notice.',
    )
