"""Database regressions for platform-admin allocation of legacy wallet credit."""

from uuid import UUID

import pytest
from sqlalchemy import delete, event, select

from app.models.audit_log import AuditLog
from app.models.billing_wallet import Wallet, WalletLedgerEntry
from app.models.platform_admin import PlatformAdmin
from app.models.wallet_finance import WalletNotification
from app.services import billing_service


ALLOCATION_KEY = 'legacy-regression-00089'
ALLOCATION_REFERENCE = f'legacy-wallet-allocation:{ALLOCATION_KEY}'
KEY_PREFIX = f'legacy-allocation:{ALLOCATION_KEY}'
AUDIT_ACTION = 'platform_billing.legacy_balance_allocated'
REASON = 'Verified legacy credit with the account owner'
CREDIT_CENTS = 1250


@pytest.fixture
def make_allocation(client, db_session, register_org):
    operator, recipient = register_org(), register_org()
    operator_id = UUID(operator['user']['id'])
    operator_org_id = UUID(operator['organization']['id'])
    recipient_id = UUID(recipient['user']['id'])
    recipient_org_id = UUID(recipient['organization']['id'])
    db_session.add(PlatformAdmin(user_id=operator_id, organization_id=operator_org_id))
    destination = billing_service.wallet(db_session, recipient_org_id, recipient_id)
    destination.currency = 'USD'
    db_session.commit()
    destination_id = destination.id

    def make(*, credit_cents=CREDIT_CENTS, currency='USD'):
        source = Wallet(organization_id=recipient_org_id, owner_user_id=None, currency=currency)
        db_session.add(source)
        db_session.flush()
        if credit_cents:
            billing_service._entry(db_session, source, 'credit_granted', credit_cents, 'legacy-regression-seed')
        db_session.commit()
        source_id = source.id
        url = f'/api/v1/admin/billing/legacy-wallets/{source_id}/allocations'

        def post(**overrides):
            body = {
                'user_id': str(recipient_id),
                'amount_cents': CREDIT_CENTS,
                'idempotency_key': ALLOCATION_KEY,
                'note': f'  {REASON}  ',
            }
            return client.post(url, headers=operator['headers'], json={**body, **overrides})

        return post, source_id, destination_id, recipient_id, recipient_org_id, operator_id, operator_org_id

    return make


def _available(db, wallet_id):
    return billing_service.balances(db, db.get(Wallet, wallet_id))['available_cents']


def _effects(db, source_id, organization_id):
    entries = db.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == organization_id,
        WalletLedgerEntry.idempotency_key.in_((f'{KEY_PREFIX}:out', f'{KEY_PREFIX}:in')),
    )).all()
    notices = db.scalars(select(WalletNotification).where(
        WalletNotification.organization_id == organization_id,
        WalletNotification.notification_type == 'wallet_legacy_credit',
    )).all()
    audits = db.scalars(select(AuditLog).where(
        AuditLog.resource_id == source_id,
        AuditLog.action == AUDIT_ACTION,
    )).all()
    return entries, notices, audits


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    assert response.json()['error'] == {'code': code, 'message': message}


def test_allocate_full_legacy_balance_and_replay_without_duplicate_entries(make_allocation, db_session):
    post, source_id, destination_id, recipient_id, org_id, operator_id, operator_org_id = make_allocation()
    initial_destination = _available(db_session, destination_id)
    assert _available(db_session, source_id) == CREDIT_CENTS
    expected = {
        'status': 'completed',
        'source_wallet_id': str(source_id),
        'wallet_id': str(destination_id),
        'user_id': str(recipient_id),
        'amount_cents': CREDIT_CENTS,
        'currency': 'USD',
    }

    completed = post()
    assert completed.status_code == 200, completed.text
    assert completed.json() == {**expected, 'idempotent_replay': False}
    assert _available(db_session, source_id) == 0
    assert _available(db_session, destination_id) == initial_destination + CREDIT_CENTS

    replay = post()
    assert replay.status_code == 200, replay.text
    assert replay.json() == {**expected, 'idempotent_replay': True}

    _assert_error(
        post(amount_cents=CREDIT_CENTS - 1), 409, 'CONFLICT',
        'This allocation key was already used with different details.',
    )
    assert _available(db_session, source_id) == 0
    assert _available(db_session, destination_id) == initial_destination + CREDIT_CENTS

    entries, notices, audits = _effects(db_session, source_id, org_id)
    assert len(entries) == 2
    assert {
        row.idempotency_key: (row.wallet_id, row.amount_cents, row.entry_type, row.reference, row.note)
        for row in entries
    } == {
        f'{KEY_PREFIX}:out': (source_id, -CREDIT_CENTS, 'manual_adjustment', ALLOCATION_REFERENCE, f'Allocation out: {REASON}'),
        f'{KEY_PREFIX}:in': (destination_id, CREDIT_CENTS, 'manual_adjustment', ALLOCATION_REFERENCE, f'Allocation in: {REASON}'),
    }
    assert len(notices) == 1
    notice = notices[0]
    assert notice.user_id == recipient_id
    assert notice.idempotency_key == f'{KEY_PREFIX}:notice'
    assert notice.body == '12.50 USD was allocated to your personal wallet.'
    assert len(audits) == 1
    audit = audits[0]
    assert audit.organization_id == operator_org_id
    assert audit.user_id == operator_id
    assert audit.new_value == {
        'target_organization_id': str(org_id),
        'target_user_id': str(recipient_id),
        'source_wallet_id': str(source_id),
        'destination_wallet_id': str(destination_id),
        'amount_cents': CREDIT_CENTS,
        'currency': 'USD',
        'reference': ALLOCATION_REFERENCE,
        'note': REASON,
    }


@pytest.mark.parametrize(
    ('currency', 'overrides', 'status', 'code', 'message'),
    [
        pytest.param('EUR', {}, 409, 'CONFLICT', 'Legacy and personal wallet currencies must match.', id='currency'),
        pytest.param('USD', {'amount_cents': CREDIT_CENTS + 1}, 402, 'HTTP_ERROR',
                     'Insufficient unallocated legacy balance.', id='insufficient'),
        pytest.param('USD', {'note': '  short  '}, 422, 'VALIDATION_ERROR',
                     'Add a reason for this balance allocation.', id='short_after_trim'),
    ],
)
def test_rejected_legacy_allocations_leave_balances_intact(
    make_allocation, db_session, currency, overrides, status, code, message,
):
    post, source_id, destination_id, _, org_id, _, _ = make_allocation(currency=currency)
    initial_destination = _available(db_session, destination_id)

    _assert_error(post(**overrides), status, code, message)

    assert _available(db_session, source_id) == CREDIT_CENTS
    assert _available(db_session, destination_id) == initial_destination
    assert _effects(db_session, source_id, org_id) == ([], [], [])


def test_allocation_rejects_source_missing_when_wallets_are_locked(make_allocation, db_session):
    post, source_id, destination_id, _, org_id, _, _ = make_allocation(credit_cents=0)
    initial_destination = _available(db_session, destination_id)
    deleted_rows = []

    def remove_source_before_lock(execute_state):
        statement = execute_state.statement
        if (
            execute_state.is_select
            and execute_state.bind_mapper is not None
            and execute_state.bind_mapper.class_ is Wallet
            and statement._for_update_arg is not None
        ):
            # Use the request transaction so the real locking SELECT sees the missing row
            # and the handler's rollback restores the fixture.
            result = execute_state.session.connection().execute(
                delete(Wallet.__table__).where(Wallet.__table__.c.id == source_id),
            )
            deleted_rows.append(result.rowcount)

    event.listen(db_session, 'do_orm_execute', remove_source_before_lock)
    try:
        response = post()
    finally:
        event.remove(db_session, 'do_orm_execute', remove_source_before_lock)

    assert deleted_rows == [1]
    _assert_error(response, 409, 'CONFLICT', 'Wallet ownership changed; reload and retry.')
    restored_source = db_session.scalar(select(Wallet).where(Wallet.id == source_id))
    assert restored_source is not None
    assert restored_source.owner_user_id is None
    assert _available(db_session, source_id) == 0
    assert _available(db_session, destination_id) == initial_destination
    assert _effects(db_session, source_id, org_id) == ([], [], [])
