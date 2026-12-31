'''Regression coverage for wallet get-or-create race handling.'''
from __future__ import annotations

from collections import deque
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models.billing_wallet import Wallet
from app.services import billing_service


def _identity(account):
    return UUID(account['organization']['id']), UUID(account['user']['id'])


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def scalar_one(self):
        if self._value is None:
            raise AssertionError('scalar_one() called without a wallet')
        return self._value


class _NestedTransaction:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self, *, user_id, wallet_lookups, flush_error):
        self._user_id = user_id
        self._wallet_lookups = deque(wallet_lookups)
        self._flush_error = flush_error
        self.added = []
        self.execute_count = 0

    def scalar(self, statement):
        return self._user_id

    def execute(self, statement):
        self.execute_count += 1
        return _Result(self._wallet_lookups.popleft())

    def begin_nested(self):
        return _NestedTransaction()

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        raise self._flush_error


def test_wallet_creates_and_reuses_wallet_for_authenticated_owner(db_session, register_org):
    org_id, user_id = _identity(register_org())

    first = billing_service.wallet(db_session, org_id, user_id)
    second = billing_service.wallet(db_session, org_id, user_id, lock=True)

    assert first.id is not None
    assert second.id == first.id
    assert second.organization_id == org_id
    assert second.owner_user_id == user_id
    assert second.currency == settings.WALLET_CURRENCY


def test_wallet_rejects_unknown_owner_in_tenant(db_session, register_org):
    org_id, _ = _identity(register_org())

    with pytest.raises(HTTPException) as missing:
        billing_service.wallet(db_session, org_id, uuid4())

    assert missing.value.status_code == 404


def test_wallet_reraises_integrity_error_when_competing_wallet_disappears():
    org_id, user_id = uuid4(), uuid4()
    error = IntegrityError('INSERT INTO wallets', {}, Exception('duplicate wallet'))
    session = _FakeSession(
        user_id=user_id,
        wallet_lookups=[None, None],
        flush_error=error,
    )

    with pytest.raises(IntegrityError) as raised:
        billing_service.wallet(session, org_id, user_id)

    assert raised.value is error
    assert session.execute_count == 2
    assert len(session.added) == 1
    created = session.added[0]
    assert created.organization_id == org_id
    assert created.owner_user_id == user_id
    assert created.currency == settings.WALLET_CURRENCY


def test_wallet_returns_competing_wallet_after_integrity_error():
    org_id, user_id = uuid4(), uuid4()
    existing = Wallet(
        organization_id=org_id,
        owner_user_id=user_id,
        currency=settings.WALLET_CURRENCY,
    )
    error = IntegrityError('INSERT INTO wallets', {}, Exception('duplicate wallet'))
    session = _FakeSession(
        user_id=user_id,
        wallet_lookups=[None, existing],
        flush_error=error,
    )

    result = billing_service.wallet(session, org_id, user_id, lock=True)

    assert result is existing
    assert session.execute_count == 2
    assert len(session.added) == 1
    assert session.added[0] is not existing
