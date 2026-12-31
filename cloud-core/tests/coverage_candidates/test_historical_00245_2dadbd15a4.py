import logging
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.ai.pricing import ModelPrice
from app.models.ai_execution import AIExecution
from app.models.billing_wallet import Wallet, WalletLedgerEntry, WalletReservation
from app.models.enums import AIExecutionStatus, AIOperationType, AIParentType, VisibilityPlatform
from app.models.visibility_project import VisibilityProject, VisibilityRun
from app.services import ai_execution_service, billing_service


PRICE = ModelPrice(input_per_mtok=Decimal('100'), output_per_mtok=Decimal('100'), currency='USD')


@pytest.fixture
def tenant(funded_register_org):
    org = funded_register_org()
    return UUID(org['organization']['id']), UUID(org['user']['id'])


@pytest.fixture
def make_run(db_session, tenant):
    organization_id, _ = tenant

    def create():
        project = VisibilityProject(organization_id=organization_id, name=f'finalize-{uuid4().hex}')
        db_session.add(project)
        db_session.flush()
        run = VisibilityRun(
            organization_id=organization_id,
            project_id=project.id,
            platform=VisibilityPlatform.OTHER,
            provider_name='test-provider',
        )
        db_session.add(run)
        db_session.flush()
        return run

    return create


def start_execution(db, run, *, user_id=None, provider='test-provider', model='test-model'):
    return ai_execution_service.start_execution(
        db,
        organization_id=run.organization_id,
        parent_type=AIParentType.VISIBILITY_RUN,
        parent_id=run.id,
        operation_type=AIOperationType.CHAT,
        provider=provider,
        model=model,
        user_id=user_id,
    )


def finalize_and_reload(db, execution, reservation_id):
    execution_id = execution.id
    ai_execution_service.finalize_success(
        db,
        execution,
        input_tokens=10_000,
        output_tokens=100,
        price=PRICE,
        provider_request_id='test-request',
        wallet_reservation_id=reservation_id,
    )
    db.expunge(execution)
    persisted = db.get(AIExecution, execution_id)
    assert persisted.status == AIExecutionStatus.SUCCEEDED.value
    assert persisted.completed_at >= persisted.started_at
    assert persisted.total_tokens == 10_100
    assert persisted.estimated_provider_cost == Decimal('1.01')
    assert persisted.actual_provider_cost is None
    assert persisted.currency == 'USD'
    assert persisted.provider_request_id == 'test-request'
    return persisted


def test_finalize_leaves_ownerless_wallet_hold_open(db_session, tenant, make_run, caplog):
    organization_id, user_id = tenant
    ownerless_wallet = Wallet(organization_id=organization_id, owner_user_id=None, currency='USD')
    db_session.add(ownerless_wallet)
    db_session.flush()
    hold = WalletReservation(
        organization_id=organization_id,
        wallet_id=ownerless_wallet.id,
        amount_cents=200,
        status='held',
        idempotency_key=f'ownerless-{uuid4().hex}',
    )
    db_session.add(hold)
    db_session.flush()
    db_session.add(WalletLedgerEntry(
        organization_id=organization_id,
        wallet_id=ownerless_wallet.id,
        entry_type='reservation',
        amount_cents=-200,
        reservation_id=hold.id,
        idempotency_key=f'res:{hold.id}',
    ))
    execution = start_execution(db_session, make_run(), user_id=user_id)
    owner_wallet = billing_service.wallet(db_session, organization_id, user_id)
    owner_balance = billing_service.balances(db_session, owner_wallet)

    with caplog.at_level(logging.ERROR, logger='app.ai_execution'):
        persisted = finalize_and_reload(db_session, execution, hold.id)

    db_session.refresh(hold)
    assert persisted.user_id == user_id
    assert (hold.status, hold.settled_cents, hold.closed_at) == ('held', None, None)
    assert billing_service.balances(db_session, owner_wallet) == owner_balance
    entries = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.reservation_id == hold.id,
    )).all()
    assert [(entry.entry_type, entry.amount_cents) for entry in entries] == [('reservation', -200)]
    assert any(
        record.name == 'app.ai_execution'
        and 'without its wallet owner' in record.getMessage()
        and str(persisted.id) in record.getMessage()
        and str(hold.id) in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize('held_cents, settles', [(104, False), (105, True)], ids=['underfunded', 'exact'])
def test_finalize_charges_rounded_usage_only_when_hold_covers_it(
    db_session, tenant, make_run, caplog, held_cents, settles,
):
    organization_id, user_id = tenant
    wallet = billing_service.wallet(db_session, organization_id, user_id)
    initial = billing_service.balances(db_session, wallet)
    hold = billing_service.reserve(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        amount_cents=held_cents,
        reference=None,
        idempotency_key=f'finalize-{uuid4().hex}',
    )
    execution = start_execution(db_session, make_run())
    held_balance = billing_service.balances(db_session, wallet)

    with caplog.at_level(logging.ERROR, logger='app.ai_execution'):
        persisted = finalize_and_reload(db_session, execution, hold.id)

    assert persisted.user_id is None
    db_session.refresh(hold)
    balance = billing_service.balances(db_session, wallet)
    entries = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.reservation_id == hold.id,
    )).all()
    ledger = sorted((entry.entry_type, entry.amount_cents) for entry in entries)
    reconciliation_logged = any(
        record.name == 'app.ai_execution'
        and 'left open for reconciliation' in record.getMessage()
        and str(persisted.id) in record.getMessage()
        and str(hold.id) in record.getMessage()
        for record in caplog.records
    )
    if settles:
        assert (hold.status, hold.settled_cents) == ('settled', 105)
        assert hold.closed_at is not None
        assert balance['consumed_cents'] == initial['consumed_cents'] + 105
        assert balance['reserved_cents'] == initial['reserved_cents']
        assert balance['available_cents'] == initial['available_cents'] - 105
        assert ledger == [('ai_usage_charge', -105), ('release', 105), ('reservation', -105)]
        assert not reconciliation_logged
    else:
        assert (hold.status, hold.settled_cents, hold.closed_at) == ('held', None, None)
        assert balance == held_balance
        assert ledger == [('reservation', -104)]
        assert reconciliation_logged


@pytest.mark.parametrize(('field', 'value', 'expected'), [
    ('status', 'failed', {'failed'}),
    ('provider', 'test-provider', {'failed', 'succeeded'}),
    ('model', 'test-model', {'failed', 'other'}),
    ('parent_type', 'visibility_run', {'failed', 'succeeded', 'other'}),
    ('parent_type', 'ai_job', set()),
    ('visibility_run_id', 'second', {'other'}),
])
def test_list_executions_applies_each_filter(db_session, tenant, make_run, field, value, expected):
    organization_id, user_id = tenant
    first_run = make_run()
    second_run = make_run()
    failed = start_execution(db_session, first_run)
    ai_execution_service.finalize_failure(
        db_session, failed, status=AIExecutionStatus.FAILED,
        error_code='provider_error', error_message='Synthetic provider failure',
    )
    succeeded = start_execution(db_session, first_run, model='other-model')
    ai_execution_service.finalize_success(
        db_session, succeeded, input_tokens=1, output_tokens=1, price=PRICE,
    )
    other = start_execution(db_session, second_run, provider='other-provider')
    ids = {'failed': failed.id, 'succeeded': succeeded.id, 'other': other.id}
    if field == 'visibility_run_id':
        value = second_run.id

    rows, total = ai_execution_service.list_executions(
        db_session, organization_id=organization_id, user_id=user_id,
        limit=10, offset=0, **{field: value},
    )

    assert total == len(expected)
    assert {row.id for row in rows} == {ids[name] for name in expected}
