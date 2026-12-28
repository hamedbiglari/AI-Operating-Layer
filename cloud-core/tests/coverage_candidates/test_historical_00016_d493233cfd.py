"""Regression tests for the wallet and execution lifecycle in invoke_once."""
from dataclasses import replace
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.ai.invocation import (
    InsufficientWalletBalance,
    ModelTarget,
    WalletBillingConfigurationError,
    invoke_once,
)
from app.ai.pricing import ConfiguredPricing
from app.core.config import settings
from app.integrations.llm.base import AdapterResult, ModelRequest, require_invocation_permit
from app.models.ai_execution import AIExecution
from app.models.billing_wallet import WalletReservation
from app.models.enums import AIAttemptReason, AIExecutionStatus
from app.services import billing_service
from app.services.ai_execution_service import InvalidExecutionChain
from tests.test_phase17_ai_execution import ctx_for, make_run


TARGET = ModelTarget('anthropic', 'invocation-regression-model')
REQUEST = ModelRequest(prompt='Regression test prompt', max_output_tokens=50)


def pricing(input_rate='1', output_rate='5', currency='USD'):
    return ConfiguredPricing(json.dumps({
        f'{TARGET.provider}/{TARGET.model}': {
            'input_per_mtok': input_rate,
            'output_per_mtok': output_rate,
            'currency': currency,
        },
    }))


class LocalAdapter:
    provider = TARGET.provider

    def __init__(self):
        self.calls = []
        self.failure = None
        self.result = AdapterResult(
            text='Local response', input_tokens=3, output_tokens=2,
            provider_request_id='local-provider-request',
        )

    def is_configured(self):
        return True

    def invoke(self, request, *, model, execution):
        require_invocation_permit(execution)
        self.calls.append((request, model, execution.id))
        if self.failure is not None:
            raise self.failure
        return self.result


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr(settings, 'WALLET_CURRENCY', 'USD')
    return LocalAdapter()


@pytest.fixture
def context_factory(client, db_session, register_org, funded_register_org, adapter):
    def make_context(*, funded=True):
        register = funded_register_org if funded else register_org
        return ctx_for(make_run(client, db_session, register()))

    return make_context


def reservations(db, ctx):
    return db.scalars(select(WalletReservation).where(
        WalletReservation.organization_id == ctx.organization_id,
    )).all()


def assert_no_invocation(db, ctx, adapter):
    assert adapter.calls == []
    assert db.scalars(select(AIExecution.id).where(
        AIExecution.organization_id == ctx.organization_id,
    )).first() is None
    assert reservations(db, ctx) == []


def wallet_balances(db, ctx):
    wallet = billing_service.wallet(db, ctx.organization_id, ctx.user_id)
    return billing_service.balances(db, wallet)


@pytest.mark.parametrize(
    ('input_rate', 'output_rate', 'currency', 'has_user', 'message'),
    [
        ('1', '5', 'EUR', True, 'Model price currency EUR does not match wallet currency USD'),
        ('-100', '0', 'USD', True, 'Unable to calculate a safe wallet reservation'),
        ('1', '5', 'USD', False, 'A wallet reservation requires a user'),
    ],
    ids=['currency-mismatch', 'negative-reservation-bound', 'missing-wallet-user'],
)
def test_billing_configuration_blocks_invocation(
    db_session, context_factory, adapter, input_rate, output_rate, currency, has_user, message,
):
    ctx = context_factory()
    if not has_user:
        ctx = replace(ctx, user_id=None)

    with pytest.raises(WalletBillingConfigurationError, match=message):
        invoke_once(
            db_session, ctx, TARGET, REQUEST, adapter=adapter,
            pricing=pricing(input_rate, output_rate, currency),
        )

    assert_no_invocation(db_session, ctx, adapter)


def test_insufficient_funds_translate_wallet_payment_required(db_session, context_factory, adapter):
    ctx = context_factory(funded=False)

    with pytest.raises(InsufficientWalletBalance, match='Insufficient wallet balance') as caught:
        invoke_once(db_session, ctx, TARGET, REQUEST, adapter=adapter, pricing=pricing())

    assert isinstance(caught.value.__cause__, HTTPException)
    assert caught.value.__cause__.status_code == 402
    assert_no_invocation(db_session, ctx, adapter)
    assert wallet_balances(db_session, ctx)['available_cents'] == 0


def test_unknown_wallet_owner_preserves_wallet_http_error(db_session, context_factory, adapter):
    ctx = replace(context_factory(), wallet_user_id=uuid4())
    before = wallet_balances(db_session, ctx)

    with pytest.raises(HTTPException) as caught:
        invoke_once(db_session, ctx, TARGET, REQUEST, adapter=adapter, pricing=pricing())

    assert caught.value.status_code == 404
    assert caught.value.detail == 'Wallet owner not found.'
    assert_no_invocation(db_session, ctx, adapter)
    assert wallet_balances(db_session, ctx) == before


def test_zero_price_succeeds_without_a_wallet_user_or_reservation(db_session, context_factory, adapter):
    ctx = replace(context_factory(funded=False), user_id=None)

    outcome = invoke_once(db_session, ctx, TARGET, REQUEST, adapter=adapter, pricing=pricing('0', '0'))

    row = outcome.execution
    db_session.refresh(row)
    assert outcome.succeeded
    assert outcome.error is None
    assert outcome.result is adapter.result
    assert row.user_id is None
    assert row.visibility_run_id == ctx.parent_id
    assert row.provider_request_id == adapter.result.provider_request_id
    assert (row.input_tokens, row.output_tokens) == (3, 2)
    assert row.estimated_provider_cost == 0
    assert adapter.calls == [(REQUEST, TARGET.model, row.id)]
    assert reservations(db_session, ctx) == []


@pytest.mark.parametrize('billable', [True, False], ids=['with-hold', 'without-hold'])
def test_execution_start_failure_unwinds_only_existing_hold(db_session, context_factory, adapter, billable):
    ctx = context_factory()
    before = wallet_balances(db_session, ctx)
    model_pricing = pricing() if billable else pricing('0', '0')

    with pytest.raises(InvalidExecutionChain, match='previous execution and attempt_reason must be given together'):
        invoke_once(
            db_session, ctx, TARGET, REQUEST, adapter=adapter, pricing=model_pricing,
            attempt_reason=AIAttemptReason.RETRY,
        )

    if billable:
        hold, = reservations(db_session, ctx)
        assert hold.status == 'released'
        assert hold.amount_cents == 1
        assert hold.closed_at is not None
        assert db_session.get(AIExecution, hold.reference.removeprefix('ai_execution:')) is None
        assert adapter.calls == []
    else:
        assert_no_invocation(db_session, ctx, adapter)
    assert wallet_balances(db_session, ctx) == before


def test_unexpected_provider_error_persists_safe_terminal_failure(db_session, context_factory, adapter):
    ctx = context_factory()
    adapter.failure = RuntimeError('private provider response body')

    outcome = invoke_once(db_session, ctx, TARGET, REQUEST, adapter=adapter, pricing=pricing())

    row = outcome.execution
    db_session.refresh(row)
    assert not outcome.succeeded
    assert outcome.result is None
    assert outcome.error is not None
    assert outcome.error.status is AIExecutionStatus.FAILED
    assert outcome.error.retryable is False
    assert outcome.error.error_code == row.error_code == 'internal_error'
    assert row.status == AIExecutionStatus.FAILED.value
    assert row.completed_at is not None
    assert row.error_message == outcome.error.safe_message == 'Internal error during invocation (RuntimeError)'
    assert row.input_tokens is None and row.output_tokens is None
    assert adapter.calls == [(REQUEST, TARGET.model, row.id)]
    hold, = reservations(db_session, ctx)
    assert hold.reference == f'ai_execution:{row.id}'
    assert hold.status == 'held'
    assert wallet_balances(db_session, ctx)['reserved_cents'] == hold.amount_cents
