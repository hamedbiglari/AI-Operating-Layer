"""Regression tests for billing_service.settle edge branches."""
from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.models.billing_wallet import WalletReservation
from app.services import billing_service


def _identity(account):
    return UUID(account["organization"]["id"]), UUID(account["user"]["id"])


def _held_reservation(db_session, org_id, user_id, *, amount_cents=500):
    return billing_service.reserve(
        db_session,
        organization_id=org_id,
        user_id=user_id,
        amount_cents=amount_cents,
        reference="settle-regression",
        idempotency_key=f"settle-regression-{uuid4().hex}",
    )


@pytest.mark.parametrize("actual_cents", ["100", -1, 1.5, None])
def test_settle_rejects_invalid_actual_cents_without_changing_hold(
    db_session, funded_register_org, actual_cents
):
    org_id, user_id = _identity(funded_register_org())
    reservation = _held_reservation(db_session, org_id, user_id)
    reservation_id = reservation.id

    with pytest.raises(HTTPException) as exc:
        billing_service.settle(
            db_session,
            organization_id=org_id,
            user_id=user_id,
            reservation_id=reservation_id,
            actual_cents=actual_cents,
        )

    assert exc.value.status_code == 422
    assert exc.value.detail == "actual_cents must be a non-negative integer."
    persisted = db_session.get(WalletReservation, reservation_id)
    assert persisted is not None
    assert persisted.status == "held"
    assert persisted.settled_cents is None


def test_settle_with_commit_rolls_back_when_already_settled_for_different_amount(
    db_session, funded_register_org
):
    org_id, user_id = _identity(funded_register_org())
    reservation = _held_reservation(db_session, org_id, user_id)
    reservation_id = reservation.id

    settled = billing_service.settle(
        db_session,
        organization_id=org_id,
        user_id=user_id,
        reservation_id=reservation_id,
        actual_cents=125,
        commit=True,
    )
    assert settled.status == "settled"
    assert settled.settled_cents == 125

    with pytest.raises(HTTPException) as exc:
        billing_service.settle(
            db_session,
            organization_id=org_id,
            user_id=user_id,
            reservation_id=reservation_id,
            actual_cents=126,
            commit=True,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Reservation already settled with a different amount."
    persisted = db_session.get(WalletReservation, reservation_id)
    assert persisted is not None
    assert persisted.status == "settled"
    assert persisted.settled_cents == 125


def test_settle_without_commit_rejects_different_amount_for_settled_reservation(
    db_session, funded_register_org
):
    org_id, user_id = _identity(funded_register_org())
    reservation = _held_reservation(db_session, org_id, user_id)
    reservation_id = reservation.id

    billing_service.settle(
        db_session,
        organization_id=org_id,
        user_id=user_id,
        reservation_id=reservation_id,
        actual_cents=125,
        commit=True,
    )

    with pytest.raises(HTTPException) as exc:
        billing_service.settle(
            db_session,
            organization_id=org_id,
            user_id=user_id,
            reservation_id=reservation_id,
            actual_cents=126,
            commit=False,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Reservation already settled with a different amount."
    persisted = db_session.get(WalletReservation, reservation_id)
    assert persisted is not None
    assert persisted.status == "settled"
    assert persisted.settled_cents == 125


def test_settle_with_commit_rolls_back_when_reservation_is_not_held(
    db_session, funded_register_org
):
    org_id, user_id = _identity(funded_register_org())
    reservation = _held_reservation(db_session, org_id, user_id)
    reservation_id = reservation.id

    billing_service.release(
        db_session,
        organization_id=org_id,
        user_id=user_id,
        reservation_id=reservation_id,
    )

    with pytest.raises(HTTPException) as exc:
        billing_service.settle(
            db_session,
            organization_id=org_id,
            user_id=user_id,
            reservation_id=reservation_id,
            actual_cents=100,
            commit=True,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Reservation is released; only a held reservation can be settled."
    persisted = db_session.get(WalletReservation, reservation_id)
    assert persisted is not None
    assert persisted.status == "released"
    assert persisted.settled_cents is None


def test_settle_without_commit_rejects_non_held_reservation(
    db_session, funded_register_org
):
    org_id, user_id = _identity(funded_register_org())
    reservation = _held_reservation(db_session, org_id, user_id)
    reservation_id = reservation.id

    billing_service.release(
        db_session,
        organization_id=org_id,
        user_id=user_id,
        reservation_id=reservation_id,
    )

    with pytest.raises(HTTPException) as exc:
        billing_service.settle(
            db_session,
            organization_id=org_id,
            user_id=user_id,
            reservation_id=reservation_id,
            actual_cents=100,
            commit=False,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Reservation is released; only a held reservation can be settled."
    persisted = db_session.get(WalletReservation, reservation_id)
    assert persisted is not None
    assert persisted.status == "released"
    assert persisted.settled_cents is None
