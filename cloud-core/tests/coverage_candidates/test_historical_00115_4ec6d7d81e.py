"""Regression coverage for vacation replies and inbound envelope validation."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.api.v1 import support
from app.models.ai_center import AIRoutingPolicy
from app.models.lifecycle_email import EmailOutbox
from app.models.support_ticket import SupportTicket, SupportTicketMessage, SupportVacation
from app.services.support_dialogue import handoff_message, pending_message
from app.workers.tasks import dispatch_email_outbox


@pytest.fixture
def owner(monkeypatch, register_org):
    monkeypatch.setattr(dispatch_email_outbox, "delay", lambda: None)
    monkeypatch.setattr(support.settings, "SUPPORT_EMAIL", "support@example.dev")
    return register_org()


@pytest.fixture
def make_ticket(db_session, owner):
    def create(*, language="en", body="How do I reset?"):
        ticket = SupportTicket(
            organization_id=UUID(owner["organization"]["id"]),
            user_id=UUID(owner["user"]["id"]),
            subject="Reset help",
            language=language,
            status="open",
            last_message_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        )
        db_session.add(ticket)
        db_session.flush()
        message = SupportTicketMessage(
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            author_user_id=ticket.user_id,
            author_kind="user",
            source="dashboard",
            body=body,
        )
        db_session.add(message)
        db_session.flush()
        return ticket, message

    return create


def configure_vacation(db, *, enabled, answers=(), policy_id=None):
    config = db.get(SupportVacation, 1)
    if config is None:
        config = SupportVacation(id=1)
        db.add(config)
    config.enabled = enabled
    config.answers = list(answers)
    config.policy_id = policy_id
    config.generation = 17
    db.flush()


def assistant_messages(db, ticket):
    return db.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.author_kind == "assistant",
    )).all()


def support_notifications(db, ticket):
    return db.scalars(select(EmailOutbox).where(
        EmailOutbox.organization_id == ticket.organization_id,
        EmailOutbox.kind == "support",
    )).all()


def assert_notification(db, ticket, reply, owner):
    notification, = support_notifications(db, ticket)
    assert notification.idempotency_key == f"support:{ticket.id}:{reply.id}"
    assert notification.recipient == owner["user"]["email"]
    assert notification.headers["Reply-To"] == f"support+{ticket.id}@example.dev"
    assert notification.status == "pending"
    assert reply.body in notification.text_body


def test_disabled_vacation_clears_only_current_ticket_assistant_placeholders(db_session, make_ticket):
    configure_vacation(db_session, enabled=False, answers=[
        {"language": "en", "question": "How do I reset?", "answer": "Use the reset link."},
    ])
    ticket, message = make_ticket(body=pending_message("en"))
    other_ticket, _ = make_ticket()
    stale_ids = set()
    for thread, body in [
        (ticket, pending_message("en")),
        (ticket, pending_message("fa")),
        (ticket, "An earlier completed answer."),
        (other_ticket, pending_message("en")),
    ]:
        row = SupportTicketMessage(
            organization_id=thread.organization_id,
            ticket_id=thread.id,
            author_kind="assistant",
            source="dashboard",
            body=body,
        )
        db_session.add(row)
        db_session.flush()
        if thread.id == ticket.id and body in {pending_message("en"), pending_message("fa")}:
            stale_ids.add(row.id)
    before = ticket.last_message_at

    assert support._vacation_reply(db_session, ticket, message) is None
    db_session.flush()
    db_session.refresh(ticket)

    remaining, = assistant_messages(db_session, ticket)
    assert remaining.body == "An earlier completed answer."
    assert all(db_session.get(SupportTicketMessage, row_id) is None for row_id in stale_ids)
    other_placeholder, = assistant_messages(db_session, other_ticket)
    assert other_placeholder.body == pending_message("en")
    db_session.refresh(message)
    assert message.body == pending_message("en")
    assert ticket.status == "open"
    assert ticket.last_message_at == before
    assert support_notifications(db_session, ticket) == []


def test_normalized_unique_answer_waits_for_customer(db_session, make_ticket, owner):
    answer = "Use the reset link."
    configure_vacation(db_session, enabled=True, answers=[
        {"language": "en", "question": "How do I reset?", "answer": answer},
        {"language": "en", "question": "HOW DO I RESET!", "answer": answer},
        {"language": "fa", "question": "How do I reset?", "answer": "Wrong language."},
    ])
    ticket, message = make_ticket(body="ＨＯＷ   DO I RESET??")
    before = ticket.last_message_at

    assert support._vacation_reply(db_session, ticket, message) is None
    db_session.flush()
    db_session.refresh(ticket)

    reply, = assistant_messages(db_session, ticket)
    assert reply.body == answer
    assert reply.source == "dashboard"
    assert ticket.status == "waiting_on_user"
    assert ticket.last_message_at > before
    assert_notification(db_session, ticket, reply, owner)


def test_unmatched_question_with_policy_creates_pending_turn(db_session, make_ticket):
    ticket, message = make_ticket(language="fa", body="چطور حسابم را بازیابی کنم؟")
    policy = AIRoutingPolicy(
        organization_id=ticket.organization_id,
        name=f"vacation-regression-{uuid4()}",
        mode="manual_single",
    )
    db_session.add(policy)
    db_session.flush()
    configure_vacation(db_session, enabled=True, policy_id=policy.id)
    before = ticket.last_message_at

    job = support._vacation_reply(db_session, ticket, message)
    db_session.flush()
    db_session.refresh(ticket)

    placeholder, = assistant_messages(db_session, ticket)
    assert placeholder.body == pending_message("fa")
    assert placeholder.source == "dashboard"
    assert job == {
        "ticket_id": str(ticket.id),
        "user_message_id": str(message.id),
        "assistant_message_id": str(placeholder.id),
        "generation": 17,
        "policy_id": str(policy.id),
    }
    assert ticket.status == "open"
    assert ticket.last_message_at == before
    assert support_notifications(db_session, ticket) == []


@pytest.mark.parametrize("language", ["en", "fa"])
@pytest.mark.parametrize("answers_for_question", [(), ("Use the link.", "Contact billing.")], ids=["no-match", "ambiguous"])
def test_no_unique_answer_without_policy_hands_off_to_admin(
    db_session, make_ticket, owner, language, answers_for_question,
):
    question = "How do I reset?" if language == "en" else "چطور حسابم را بازیابی کنم؟"
    configure_vacation(db_session, enabled=True, answers=[
        {"language": language, "question": question, "answer": answer}
        for answer in answers_for_question
    ])
    ticket, message = make_ticket(language=language, body=question)
    before = ticket.last_message_at

    assert support._vacation_reply(db_session, ticket, message) is None
    db_session.flush()
    db_session.refresh(ticket)

    reply, = assistant_messages(db_session, ticket)
    assert reply.organization_id == ticket.organization_id
    assert reply.source == "dashboard"
    assert reply.body == handoff_message(language)
    assert ticket.status == "waiting_on_admin"
    assert ticket.last_message_at > before
    assert_notification(db_session, ticket, reply, owner)


_RECIPIENT_FORMAT_ERROR = "Recipient must use support+<ticket UUID>@ the configured support domain."


@pytest.mark.parametrize(("field", "invalid_value", "error_message"), [
    ("to", "support+tag@example.net", _RECIPIENT_FORMAT_ERROR),
    ("to", "help+tag@example.dev", _RECIPIENT_FORMAT_ERROR),
    ("to", "support@example.dev", _RECIPIENT_FORMAT_ERROR),
    ("to", "support+not-a-uuid@example.dev", "Ticket recipient address is invalid."),
    ("message_id", "   ", "The inbound Message-ID is invalid."),
])
def test_inbound_rejects_bad_envelope_without_changing_ticket(
    client, db_session, make_ticket, owner, monkeypatch, field, invalid_value, error_message,
):
    token = "fake-inbound-test-token"
    monkeypatch.setattr(support.settings, "INBOUND_EMAIL_WEBHOOK_SECRET", SecretStr(token))
    ticket, message = make_ticket()
    before = ticket.last_message_at
    payload = {
        "to": f"support+{ticket.id}@example.dev",
        "from_email": owner["user"]["email"],
        "message_id": "<incoming@example.dev>",
        "text": "A follow-up from the customer.",
    }
    payload[field] = invalid_value

    response = client.post(
        "/api/v1/support/inbound/email",
        headers={"X-Aiol-Inbound-Token": token},
        json=payload,
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"] == {"code": "VALIDATION_ERROR", "message": error_message}
    db_session.refresh(ticket)
    assert ticket.status == "open"
    assert ticket.last_message_at == before
    message_ids = db_session.scalars(select(SupportTicketMessage.id).where(
        SupportTicketMessage.ticket_id == ticket.id,
    )).all()
    assert message_ids == [message.id]
    assert support_notifications(db_session, ticket) == []
