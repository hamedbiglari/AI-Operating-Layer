"""Regression tests for finance request replay, atomicity, and reconciliation."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app.api.v1 import auth
from app.models.audit_log import AuditLog
from app.models.billing_wallet import Payment, WalletLedgerEntry
from app.models.coupon import Coupon, CouponRedemption
from app.models.user import User
from app.models.wallet_finance import WalletFinanceRequest, WalletNotification
from app.services import billing_service as billing
from app.services import wallet_finance_service as finance


@pytest.fixture
def finance_account(db_session, register_org, monkeypatch):
    # Give each service transaction its own savepoint inside the fixture's
    # outer transaction, so service rollbacks preserve committed setup rows.
    monkeypatch.setattr(db_session, 'join_transaction_mode', 'create_savepoint')
    monkeypatch.setattr(auth, '_record_successful_login', lambda db, user: None)
    account = register_org()
    return {
        'organization_id': UUID(account['organization']['id']),
        'user_id': UUID(account['user']['id']),
    }


@pytest.fixture
def coupon_code(db_session, finance_account):
    code = 'FINANCE10'
    db_session.add(Coupon(
        organization_id=finance_account['organization_id'],
        code=code,
        name='Ten percent off',
        discount_type='percent',
        discount_value=10,
        starts_at=datetime.now(timezone.utc) - timedelta(days=1),
    ))
    db_session.commit()
    return code


def _submission(account, key):
    return dict(account, request_type='top_up', amount_cents=1000, idempotency_key=key)


def _assert_only_created_request(db, organization_id, request_id):
    assert db.scalars(select(WalletFinanceRequest.id).where(
        WalletFinanceRequest.organization_id == organization_id,
    )).all() == [request_id]
    assert db.execute(select(
        WalletNotification.finance_request_id, WalletNotification.notification_type,
    ).where(WalletNotification.organization_id == organization_id)).all() == [
        (request_id, 'wallet_request_received'),
    ]
    assert db.scalars(select(AuditLog.resource_id).where(
        AuditLog.organization_id == organization_id,
        AuditLog.action == 'wallet.finance_request.created',
    )).all() == [request_id]


@pytest.mark.parametrize(
    ('scenario', 'expected_error'),
    [
        ('same_details', None),
        ('different_owner', (404, 'Wallet request not found.')),
        ('different_amount', (409, 'This request key was already used with different finance details.')),
    ],
)
def test_request_discovered_after_wallet_lookup(
    db_session, finance_account, monkeypatch, scenario, expected_error,
):
    original_submission = _submission(finance_account, 'post-lock-replay')
    retry = original_submission.copy()
    organization_id = finance_account['organization_id']
    if scenario == 'different_owner':
        other_user = User(
            organization_id=organization_id,
            email=f'wallet-{uuid4().hex}@example.test',
            name='Other wallet owner',
        )
        db_session.add(other_user)
        db_session.flush()
        retry['user_id'] = other_user.id
        db_session.commit()
    elif scenario == 'different_amount':
        retry['amount_cents'] = 1200

    real_wallet = billing.wallet
    winner = None

    def publish_request_before_lock(db, organization_id, user_id, *, lock=False):
        nonlocal winner
        # Place the winning write between the initial read and the lock.
        monkeypatch.setattr(billing, 'wallet', real_wallet)
        winner = finance.create_finance_request(db, **original_submission)
        return real_wallet(db, organization_id, user_id, lock=lock)

    monkeypatch.setattr(billing, 'wallet', publish_request_before_lock)
    if expected_error is None:
        replayed = finance.create_finance_request(db_session, **retry)
        assert winner is not None
        assert replayed == winner
    else:
        with pytest.raises(HTTPException) as error:
            finance.create_finance_request(db_session, **retry)
        assert (error.value.status_code, error.value.detail) == expected_error
        assert winner is not None

    assert winner['requested_by_user_id'] == finance_account['user_id']
    assert winner['amount_cents'] == 1000
    assert winner['status'] == 'pending'
    _assert_only_created_request(db_session, organization_id, winner['id'])


@pytest.mark.parametrize(
    ('stage', 'detail'),
    [
        ('coupon_parent_flush', 'The finance request conflicts with an existing request.'),
        ('commit', 'The finance request was already submitted or conflicts with another ledger event.'),
    ],
)
def test_finance_constraint_conflict_rolls_back_coupon_and_request_side_effects(
    db_session, finance_account, coupon_code, stage, detail,
):
    existing = finance.create_finance_request(
        db_session, **_submission(finance_account, 'existing-finance-request'),
    )
    attempted = _submission(finance_account, 'conflicting-finance-request')
    attempted['coupon_code'] = coupon_code
    organization_id = finance_account['organization_id']

    if stage == 'coupon_parent_flush':
        event_name = 'before_flush'

        def collide(session, flush_context, instances):
            for row in session.new:
                if isinstance(row, WalletFinanceRequest) and row.idempotency_key == attempted['idempotency_key']:
                    row.public_reference = existing['public_reference']
    else:
        event_name = 'before_commit'

        def collide(session):
            row = session.execute(select(WalletFinanceRequest).where(
                WalletFinanceRequest.organization_id == organization_id,
                WalletFinanceRequest.idempotency_key == attempted['idempotency_key'],
            )).scalar_one()
            row.public_reference = existing['public_reference']

    event.listen(db_session, event_name, collide)
    try:
        with pytest.raises(HTTPException) as error:
            finance.create_finance_request(db_session, **attempted)
    finally:
        event.remove(db_session, event_name, collide)

    assert (error.value.status_code, error.value.detail) == (409, detail)
    assert isinstance(error.value.__cause__, IntegrityError)
    _assert_only_created_request(db_session, organization_id, existing['id'])
    assert db_session.scalars(select(CouponRedemption.id).where(
        CouponRedemption.organization_id == organization_id,
    )).all() == []

    retried = finance.create_finance_request(db_session, **attempted)
    assert retried['id'] != existing['id']
    assert retried['status'] == 'pending'
    assert retried['payment_amount_cents'] == 900
    assert retried['discount_cents'] == 100
    redemption = db_session.execute(select(CouponRedemption).where(
        CouponRedemption.finance_request_id == retried['id'],
    )).scalar_one()
    assert (redemption.coupon_code, redemption.status) == (coupon_code, 'reserved')


def test_top_up_reconciliation_preserves_coupon_and_blocks_duplicate_payment(
    db_session, finance_account, coupon_code,
):
    organization_id = finance_account['organization_id']
    discounted = finance.create_finance_request(
        db_session,
        **_submission(finance_account, 'discounted-finance-topup'),
        coupon_code=f'  {coupon_code.lower()}  ',
    )
    assert discounted['status'] == 'pending'
    assert (discounted['amount_cents'], discounted['payment_amount_cents'], discounted['discount_cents']) == (1000, 900, 100)
    original_id = discounted['id']
    redemption_query = select(CouponRedemption).where(CouponRedemption.finance_request_id == original_id)
    assert db_session.execute(redemption_query).scalar_one().status == 'reserved'
    wallet = billing.wallet(db_session, **finance_account)
    before = billing.balances(db_session, wallet)['available_cents']

    # The payment provider ID also stores the manual prefix and tenant UUID.
    reference = 'TEST-PAY-00034'
    review = {
        'organization_id': organization_id,
        'actor_user_id': finance_account['user_id'],
        'action': 'complete',
        'external_reference': reference,
        'note': None,
    }
    completed = finance.review_finance_request(db_session, request_id=original_id, **review)
    assert completed['status'] == 'completed'
    assert completed['external_reference'] == reference
    assert (completed['coupon_id'], completed['coupon_code'], completed['discount_cents']) == (
        discounted['coupon_id'], coupon_code, 100,
    )

    duplicate = finance.create_finance_request(
        db_session, **_submission(finance_account, 'duplicate-finance-topup'),
    )
    with pytest.raises(HTTPException) as error:
        finance.review_finance_request(db_session, request_id=duplicate['id'], **review)
    assert (error.value.status_code, error.value.detail) == (
        409, 'That external payment reference has already been reconciled.',
    )

    payments = db_session.scalars(select(Payment).where(
        Payment.organization_id == organization_id, Payment.provider == 'manual',
    )).all()
    assert len(payments) == 1
    payment = payments[0]
    assert payment.provider_payment_id == f'manual:{organization_id}:{reference}'
    assert (payment.amount_cents, payment.status) == (900, 'succeeded')
    entries = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.payment_id == payment.id,
    )).all()
    assert sorted(entry.amount_cents for entry in entries) == [100, 900]
    assert billing.balances(db_session, wallet)['available_cents'] == before + 1000
    redemption = db_session.execute(redemption_query).scalar_one()
    assert redemption.status == 'redeemed'
    assert redemption.redeemed_at is not None
    assert db_session.get(WalletFinanceRequest, original_id).payment_id == payment.id
    duplicate_row = db_session.get(WalletFinanceRequest, duplicate['id'])
    assert duplicate_row.status == 'pending'
    assert duplicate_row.payment_id is None
    assert duplicate_row.external_reference is None
