'''Database regressions for manual wallet finance review.'''

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app.models.audit_log import AuditLog
from app.models.billing_wallet import Payment, WalletLedgerEntry, WalletReservation
from app.models.coupon import Coupon, CouponRedemption
from app.models.wallet_finance import WalletFinanceRequest, WalletNotification
from app.services import auth_service, billing_service
from app.services import wallet_finance_service as finance


@pytest.fixture
def wallet_owner(db_session):
    unique = uuid4().hex
    organization, owner = auth_service.register_organization(
        db_session,
        organization_name=f'Finance review {unique}',
        owner_email=f'finance-{unique}@example.test',
        owner_name='Finance Review Owner',
        owner_password=None,
    )
    return organization.id, owner.id


def _request(db, owner, request_type, key, *, coupon_code=None):
    organization_id, user_id = owner
    return finance.create_finance_request(
        db,
        organization_id=organization_id,
        user_id=user_id,
        request_type=request_type,
        amount_cents=1000,
        idempotency_key=key,
        coupon_code=coupon_code,
    )['id']


def _complete(db, owner, request_id, reference):
    organization_id, user_id = owner
    return finance.review_finance_request(
        db,
        organization_id=organization_id,
        actor_user_id=user_id,
        request_id=request_id,
        action='complete',
        external_reference=reference,
        note=None,
    )


def _completion_notice(db, request_id):
    return db.execute(
        select(WalletNotification).where(
            WalletNotification.finance_request_id == request_id,
            WalletNotification.notification_type == 'wallet_request_completed',
        )
    ).scalar_one_or_none()


def test_top_up_reconciliation_preserves_coupon_and_blocks_duplicate_payment(db_session, wallet_owner):
    organization_id, _ = wallet_owner
    code = 'REVIEW10'
    db_session.add(Coupon(
        code=code,
        name='Ten percent',
        organization_id=organization_id,
        discount_type='percent',
        discount_value=10,
        starts_at=datetime.now(timezone.utc) - timedelta(days=1),
    ))
    db_session.flush()
    first_id = _request(db_session, wallet_owner, 'top_up', 'coupon-top-up-first', coupon_code=code)
    second_id = _request(db_session, wallet_owner, 'top_up', 'coupon-top-up-second')
    reference = 'BANK-TOP-UP-230'

    completed = _complete(db_session, wallet_owner, first_id, f'  {reference}  ')

    assert completed['status'] == 'completed'
    assert completed['external_reference'] == reference
    assert completed['coupon_code'] == code
    assert completed['discount_cents'] == 100
    assert completed['payment_amount_cents'] == 900
    first = db_session.get(WalletFinanceRequest, first_id)
    payment = db_session.get(Payment, first.payment_id)
    assert (payment.provider, payment.status, payment.amount_cents) == ('manual', 'succeeded', 900)
    assert payment.provider_payment_id == f'manual:{organization_id}:{reference}'
    entries = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.payment_id == payment.id,
    )).all()
    assert sorted((entry.entry_type, entry.amount_cents, entry.reference) for entry in entries) == [
        ('credit_granted', 100, code),
        ('payment_captured', 900, reference),
    ]
    redemption = db_session.execute(select(CouponRedemption).where(
        CouponRedemption.finance_request_id == first_id,
    )).scalar_one()
    assert redemption.status == 'redeemed'
    payment_id = payment.id

    with pytest.raises(HTTPException) as conflict:
        _complete(db_session, wallet_owner, second_id, reference)

    assert conflict.value.status_code == 409
    assert conflict.value.detail == 'That external payment reference has already been reconciled.'
    second = db_session.get(WalletFinanceRequest, second_id)
    assert (second.status, second.payment_id, second.external_reference) == ('pending', None, None)
    assert db_session.get(WalletFinanceRequest, first_id).payment_id == payment_id
    assert _completion_notice(db_session, second_id) is None


def test_duplicate_payout_reference_leaves_second_withdrawal_held(db_session, wallet_owner):
    organization_id, user_id = wallet_owner
    wallet = billing_service.wallet(db_session, organization_id, user_id)
    billing_service._entry(db_session, wallet, 'credit_granted', 5000, 'payout-review-test-credit')
    db_session.flush()
    first_id = _request(db_session, wallet_owner, 'withdrawal', 'payout-first')
    second_id = _request(db_session, wallet_owner, 'withdrawal', 'payout-second')
    reference = 'PAYOUT-230'

    assert _complete(db_session, wallet_owner, first_id, reference)['status'] == 'completed'
    with pytest.raises(HTTPException) as conflict:
        _complete(db_session, wallet_owner, second_id, f'  {reference}  ')

    assert conflict.value.status_code == 409
    assert conflict.value.detail == 'This payout reference was already recorded for this wallet.'
    first = db_session.get(WalletFinanceRequest, first_id)
    second = db_session.get(WalletFinanceRequest, second_id)
    first_hold = db_session.get(WalletReservation, first.reservation_id)
    second_hold = db_session.get(WalletReservation, second.reservation_id)
    assert (first_hold.status, first_hold.settled_cents) == ('settled', 1000)
    assert (second.status, second.external_reference) == ('pending', None)
    assert (second_hold.status, second_hold.closed_at) == ('held', None)
    payouts = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.wallet_id == wallet.id,
        WalletLedgerEntry.entry_type == 'withdrawal',
        WalletLedgerEntry.reference == reference,
    )).all()
    assert [(entry.reservation_id, entry.amount_cents) for entry in payouts] == [(first_hold.id, -1000)]
    assert _completion_notice(db_session, second_id) is None


def test_commit_integrity_error_rolls_back_top_up_review(db_session, wallet_owner):
    organization_id, user_id = wallet_owner
    request_id = _request(db_session, wallet_owner, 'top_up', 'commit-error-top-up')
    reference = 'BANK-COMMIT-230'
    commit_error = IntegrityError(None, None, RuntimeError('simulated commit-time constraint failure'))

    def fail_commit(session):
        session.flush()
        raise commit_error

    event.listen(db_session, 'before_commit', fail_commit)
    try:
        with pytest.raises(HTTPException) as conflict:
            _complete(db_session, wallet_owner, request_id, reference)
    finally:
        event.remove(db_session, 'before_commit', fail_commit)

    assert conflict.value.status_code == 409
    assert conflict.value.detail == 'The bank reference or ledger event was already recorded.'
    assert conflict.value.__cause__ is commit_error
    pending = db_session.get(WalletFinanceRequest, request_id)
    assert (pending.status, pending.payment_id, pending.processed_at) == ('pending', None, None)
    assert pending.external_reference is None
    assert db_session.scalar(select(Payment.id).where(
        Payment.organization_id == organization_id,
        Payment.idempotency_key == f'manual-finance:{request_id}',
    )) is None
    assert db_session.scalar(select(WalletLedgerEntry.id).where(
        WalletLedgerEntry.wallet_id == pending.wallet_id,
        WalletLedgerEntry.idempotency_key == f'finance-payment:{request_id}',
    )) is None
    assert _completion_notice(db_session, request_id) is None
    assert db_session.scalar(select(AuditLog.id).where(
        AuditLog.resource_id == request_id,
        AuditLog.action == 'wallet.finance_request.completed',
    )) is None

    assert _complete(db_session, wallet_owner, request_id, reference)['status'] == 'completed'
    assert _completion_notice(db_session, request_id).user_id == user_id


def test_completed_request_without_requesting_user_skips_notification_but_audits(
    db_session, wallet_owner, monkeypatch,
):
    organization_id, actor_user_id = wallet_owner
    request_id = _request(db_session, wallet_owner, 'top_up', 'no-requesting-user-top-up')
    wallet = billing_service.wallet(db_session, organization_id, actor_user_id)
    row = db_session.get(WalletFinanceRequest, request_id)
    row.requested_by_user_id = None
    db_session.flush()

    monkeypatch.setattr(finance, '_request_wallet', lambda db, request: wallet)

    completed = _complete(db_session, wallet_owner, request_id, 'BANK-NO-USER-230')

    assert completed['status'] == 'completed'
    assert completed['external_reference'] == 'BANK-NO-USER-230'
    assert completed['processed_by_user_id'] == actor_user_id
    assert completed['requested_by_user_id'] is None
    assert _completion_notice(db_session, request_id) is None
    audit = db_session.execute(select(AuditLog).where(
        AuditLog.organization_id == organization_id,
        AuditLog.resource_type == 'wallet_finance_request',
        AuditLog.resource_id == request_id,
        AuditLog.action == 'wallet.finance_request.completed',
    )).scalar_one()
    assert audit.user_id == actor_user_id
    assert audit.new_value['status'] == 'completed'
    assert audit.new_value['external_reference'] == 'BANK-NO-USER-230'