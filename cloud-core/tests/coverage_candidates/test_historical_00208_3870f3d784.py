"""Regression coverage for email change request rate limiting and delivery rollback."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models.email_change import EmailChangeRequest
from app.models.user import User
from app.services import email_change_service, email_delivery


def _seed_request(db, user, *, new_email, created_at, consumed_at=None):
    row = EmailChangeRequest(
        user_id=user.id,
        organization_id=user.organization_id,
        new_email=new_email,
        code_hash="hash",
        expires_at=created_at + timedelta(minutes=10),
        created_at=created_at,
        consumed_at=consumed_at,
    )
    db.add(row)
    return row


def test_request_rate_limits_fifth_recent_request_and_reports_oldest_retry(
    db_session, register_org, monkeypatch,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    fixed_now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(email_change_service, "_now", lambda: fixed_now)
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)

    oldest = fixed_now - timedelta(minutes=45)
    for index in range(email_change_service.MAX_REQUESTS_PER_HOUR):
        _seed_request(
            db_session,
            user,
            new_email=f"old{index}@example.com",
            created_at=oldest + timedelta(minutes=index),
        )
    db_session.flush()

    outcome = email_change_service.request(
        db_session, user=user, new_email="new@example.com",
    )

    assert outcome.kind == "too_many_requests"
    assert outcome.retry_after_seconds == 901
    assert db_session.scalar(
        select(func.count()).select_from(EmailChangeRequest).where(
            EmailChangeRequest.user_id == user.id,
        )
    ) == email_change_service.MAX_REQUESTS_PER_HOUR


@pytest.mark.parametrize(
    "error_factory",
    [
        lambda: email_delivery.DeliveryFailed("smtp unavailable"),
        lambda: email_delivery.DeliveryNotConfigured("smtp not configured"),
    ],
    ids=["delivery_failed", "delivery_not_configured"],
)
def test_request_rolls_back_pending_change_when_delivery_fails(
    db_session, register_org, monkeypatch, error_factory,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    sent = []

    def fail_send(**kwargs):
        sent.append(kwargs)
        raise error_factory()

    monkeypatch.setattr(email_delivery, "send", fail_send)

    outcome = email_change_service.request(
        db_session, user=user, new_email="  New.Address@Example.COM ",
    )

    assert outcome.kind == "delivery_unavailable"
    assert sent and sent[0]["to"] == "new.address@example.com"
    assert db_session.scalar(
        select(func.count()).select_from(EmailChangeRequest).where(
            EmailChangeRequest.user_id == user.id,
        )
    ) == 0
