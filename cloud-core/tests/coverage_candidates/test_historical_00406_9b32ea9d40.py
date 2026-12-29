import re

from sqlalchemy import func, select

from app.models.login_code import LoginCode
from app.models.user import User
from app.services import email_delivery
from app.services.login_code_service import request_code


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


def test_request_code_keeps_accepted_outcome_when_delivery_fails(db_session, register_org, monkeypatch, caplog):
    email = _registered_email(register_org)
    attempts = []
    delivery = []

    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)

    def fail_delivery(**kwargs):
        attempts.append(kwargs)
        raise email_delivery.DeliveryFailed("smtp unavailable")

    monkeypatch.setattr(email_delivery, "send", fail_delivery)

    outcome = request_code(db_session, email=email, enqueue=lambda task, *args: delivery.append((task, args)))

    assert outcome.kind == "accepted" and outcome.challenge
    assert attempts == []
    rows = _login_codes_for(db_session, email)
    assert len(rows) == 1 and str(rows[0].id) == outcome.challenge
    [(task, args)] = delivery
    task(*args)
    assert len(attempts) == 1
    assert attempts[0]["to"] == email
    assert len(_login_codes_for(db_session, email)) == 1
    assert "Sign-in email delivery could not be confirmed" in caplog.text
    assert attempts[0]["body"] not in caplog.text
    assert "smtp unavailable" not in caplog.text


def test_request_code_persists_challenge_when_delivery_succeeds(db_session, register_org, monkeypatch):
    email = _registered_email(register_org)
    sent = []

    monkeypatch.setattr(email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(email_delivery, "send", lambda **kwargs: sent.append(kwargs))

    def deliver_after_commit(task, *args):
        assert not db_session.in_transaction()
        task(*args)

    outcome = request_code(db_session, email=email, enqueue=deliver_after_commit)

    assert outcome.kind == "accepted"
    assert outcome.challenge
    assert len(sent) == 1
    assert sent[0]["to"] == email
    assert re.search(r"\b[0-9]{6}\b", sent[0]["body"])

    rows = _login_codes_for(db_session, email)
    assert len(rows) == 1
    assert str(rows[0].id) == outcome.challenge
    assert rows[0].code_hash
