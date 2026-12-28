import re

from sqlalchemy import func, select

from app.models.login_code import LoginCode
from app.models.user import User
from app.services import email_delivery
from app.services.login_code_service import Outcome, request_code


def _registered_email(register_org):
    org = register_org()
    return org["user"]["email"]


def _login_codes_for(db_session, email):
    user_id = db_session.execute(
        select(User.id).where(func.lower(User.email) == email.lower())
    ).scalar_one()
    return db_session.execute(
        select(LoginCode).where(LoginCode.user_id == user_id)
    ).scalars().all()


def test_request_code_rolls_back_when_delivery_fails(db_session, register_org, monkeypatch):
    email = _registered_email(register_org)
    attempts = []

    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)

    def fail_delivery(**kwargs):
        attempts.append(kwargs)
        raise email_delivery.DeliveryFailed("smtp unavailable")

    monkeypatch.setattr(email_delivery, "send", fail_delivery)

    outcome = request_code(db_session, email=email)

    assert outcome == Outcome("delivery_unavailable")
    assert outcome.challenge is None
    assert len(attempts) == 1
    assert attempts[0]["to"] == email
    assert _login_codes_for(db_session, email) == []


def test_request_code_persists_challenge_when_delivery_succeeds(db_session, register_org, monkeypatch):
    email = _registered_email(register_org)
    sent = []

    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(email_delivery, "send", lambda **kwargs: sent.append(kwargs))

    outcome = request_code(db_session, email=email)

    assert outcome.kind == "sent"
    assert outcome.challenge
    assert len(sent) == 1
    assert sent[0]["to"] == email
    assert re.search(r"\b\d{8}\b", sent[0]["body"])

    rows = _login_codes_for(db_session, email)
    assert len(rows) == 1
    assert str(rows[0].id) == outcome.challenge
    assert rows[0].code_hash
