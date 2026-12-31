"""Regression tests for email change verification outcomes."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.email_change import EmailChangeRequest
from app.models.user import User
from app.services import email_change_service, email_delivery


def _user_from_account(db_session, account):
    return db_session.get(User, uuid.UUID(account["user"]["id"]))


def _add_request(db_session, user, new_email, code="123456"):
    now = datetime.now(timezone.utc)
    columns = {column.name for column in EmailChangeRequest.__table__.columns}
    values = {
        "user_id": user.id,
        "organization_id": user.organization_id,
        "new_email": new_email,
        "code_hash": email_change_service._hash(code, user.id, new_email),
        "failed_attempts": 0,
        "expires_at": now + timedelta(minutes=10),
        "created_at": now,
        "consumed_at": None,
    }
    row = EmailChangeRequest(**{key: value for key, value in values.items() if key in columns})
    db_session.add(row)
    db_session.flush()
    return row


def test_verify_applies_change_and_sends_notice_to_old_address(
    db_session, register_org, monkeypatch,
):
    account = register_org()
    user = _user_from_account(db_session, account)
    old_email = user.email
    new_email = f"changed-{uuid.uuid4().hex}@example.com"
    request_row = _add_request(db_session, user, new_email)

    deliveries = []
    monkeypatch.setattr(email_delivery, "send", lambda **kwargs: deliveries.append(kwargs))

    outcome = email_change_service.verify(db_session, user=user, code="123456")

    assert outcome.kind == "ok"
    assert outcome.user is user
    db_session.refresh(user)
    assert user.email == new_email
    db_session.refresh(request_row)
    assert request_row.consumed_at is not None
    assert len(deliveries) == 1
    assert deliveries[0]["to"] == old_email
    assert new_email in deliveries[0]["body"]


@pytest.mark.parametrize(
    "failure_type",
    [email_delivery.DeliveryFailed, email_delivery.DeliveryNotConfigured],
)
def test_verify_keeps_confirmed_email_when_old_address_notice_fails(
    db_session, register_org, monkeypatch, failure_type,
):
    account = register_org()
    user = _user_from_account(db_session, account)
    old_email = user.email
    new_email = f"notice-failed-{uuid.uuid4().hex}@example.com"
    request_row = _add_request(db_session, user, new_email)

    deliveries = []

    def failing_send(**kwargs):
        deliveries.append(kwargs)
        raise failure_type("smtp unavailable")

    monkeypatch.setattr(email_delivery, "send", failing_send)

    outcome = email_change_service.verify(db_session, user=user, code="123456")

    assert outcome.kind == "ok"
    assert outcome.user is user
    db_session.refresh(user)
    assert user.email == new_email
    db_session.refresh(request_row)
    assert request_row.consumed_at is not None
    assert len(deliveries) == 1
    assert deliveries[0]["to"] == old_email


def test_verify_returns_taken_and_rolls_back_on_integrity_error(
    db_session, register_org, monkeypatch,
):
    account = register_org()
    user = _user_from_account(db_session, account)
    old_email = user.email

    duplicate_account = register_org()
    duplicate_user = _user_from_account(db_session, duplicate_account)
    new_email = f"racing-{uuid.uuid4().hex}@example.com"
    duplicate_user.organization_id = user.organization_id
    duplicate_user.email = new_email
    db_session.flush()

    _add_request(db_session, user, new_email)
    db_session.commit()

    monkeypatch.setattr(email_change_service, "_taken", lambda *args, **kwargs: False)

    outcome = email_change_service.verify(db_session, user=user, code="123456")

    assert outcome.kind == "taken"
    assert outcome.user is None
    db_session.refresh(user)
    assert user.email == old_email
    stored_request = db_session.scalar(select(EmailChangeRequest).where(
        EmailChangeRequest.user_id == user.id,
        EmailChangeRequest.new_email == new_email,
    ))
    assert stored_request is not None
    assert stored_request.consumed_at is None
