"""Regression tests for signup_code_service.request_signup IP throttling."""

from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import select

from app.models.signup_code import SignupCode
from app.services import email_delivery, signup_code_service


@pytest.fixture()
def delivery(monkeypatch):
    sent = []
    monkeypatch.setattr(email_delivery, "is_configured", lambda: False)
    monkeypatch.setattr(email_delivery, "send", lambda **kwargs: sent.append(kwargs))
    return sent


def _unique_email(prefix="owner"):
    return f"{prefix}-{uuid.uuid4().hex}@example.com"


def _seed_ip_requests(db_session, *, ip, count):
    now = datetime.now(timezone.utc)
    rows = [
        SignupCode(
            email=_unique_email(f"seed-{index}"),
            organization_name="Seed Organization",
            owner_name="Seed Owner",
            website=None,
            marketing_optin=False,
            code_hash=f"{uuid.uuid4().hex}{uuid.uuid4().hex}",
            expires_at=now + timedelta(minutes=10),
            request_ip=ip,
            created_at=now - timedelta(seconds=30),
        )
        for index in range(count)
    ]
    db_session.add_all(rows)
    db_session.flush()


def _rows_for_email(db_session, email):
    return db_session.execute(select(SignupCode).where(SignupCode.email == email)).scalars().all()


@pytest.mark.parametrize(
    ("seed_count", "expected_kind", "expected_retry"),
    [
        (signup_code_service.MAX_PER_IP_PER_HOUR - 1, "delivery_unavailable", None),
        (signup_code_service.MAX_PER_IP_PER_HOUR, "rate_limited", 3600),
    ],
)
def test_ip_hourly_cap_boundary_precedes_delivery_configuration(
    db_session, delivery, seed_count, expected_kind, expected_retry
):
    ip = f"203.0.113.{uuid.uuid4().int % 250 + 1}"
    email = _unique_email()
    _seed_ip_requests(db_session, ip=ip, count=seed_count)

    outcome = signup_code_service.request_signup(
        db_session,
        email=email,
        organization_name="Toranjebin Co",
        owner_name="Marzieh",
        ip=ip,
    )

    assert outcome.kind == expected_kind
    assert outcome.retry_after_seconds == expected_retry
    assert _rows_for_email(db_session, email) == []
    assert delivery == []


@pytest.mark.parametrize("ip", [None, ""])
def test_request_without_ip_skips_ip_cap_and_uses_delivery_availability(db_session, delivery, ip):
    email = _unique_email()

    outcome = signup_code_service.request_signup(
        db_session,
        email=email,
        organization_name="Toranjebin Co",
        owner_name="Marzieh",
        ip=ip,
    )

    assert outcome.kind == "delivery_unavailable"
    assert outcome.retry_after_seconds is None
    assert _rows_for_email(db_session, email) == []
    assert delivery == []
