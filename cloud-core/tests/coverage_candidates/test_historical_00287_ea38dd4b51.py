"""Regression coverage for support message rejection and persistence."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import select

from app.api.v1 import support
from app.models.enums import UserRole
from app.models.organization import Organization
from app.models.support_ticket import SupportTicket, SupportTicketMessage
from app.models.user import User


@pytest.fixture
def closed_ticket(db_session):
    unique = uuid4().hex
    organization = Organization(name="Support Regression", slug=f"support-{unique}")
    db_session.add(organization)
    db_session.flush()

    owner = User(
        organization_id=organization.id,
        email=f"owner-{unique}@example.dev",
        name="Ticket Owner",
        role=UserRole.OWNER,
    )
    db_session.add(owner)
    db_session.flush()

    closed_at = datetime.now(timezone.utc) - timedelta(days=1)
    ticket = SupportTicket(
        organization_id=organization.id,
        user_id=owner.id,
        subject="Support message regression",
        status="closed",
        last_message_at=closed_at - timedelta(hours=1),
        closed_at=closed_at,
    )
    db_session.add(ticket)
    db_session.flush()
    return ticket, owner


def _ticket_state(ticket):
    return ticket.status, ticket.closed_at, ticket.last_message_at


def _ticket_messages(db_session, ticket):
    return db_session.scalars(
        select(SupportTicketMessage).where(
            SupportTicketMessage.organization_id == ticket.organization_id,
            SupportTicketMessage.ticket_id == ticket.id,
        )
    ).all()


@pytest.mark.parametrize("invalid_list", ["duplicate", "six-distinct"])
def test_append_rejects_invalid_attachment_list(db_session, closed_ticket, invalid_list):
    ticket, owner = closed_ticket
    attachment_id = uuid4()
    attachment_ids = (
        [attachment_id, attachment_id]
        if invalid_list == "duplicate"
        else [uuid4() for _ in range(6)]
    )
    before = _ticket_state(ticket)

    with pytest.raises(HTTPException) as caught:
        support._append(
            db_session, ticket, owner, "user", "Attachment reply",
            attachment_ids=attachment_ids,
        )

    assert caught.value.status_code == 422
    assert caught.value.detail == "A message may include up to five unique attachments."
    db_session.flush()
    db_session.refresh(ticket)
    assert _ticket_state(ticket) == before
    assert _ticket_messages(db_session, ticket) == []


def test_append_rejects_existing_provider_message(db_session, closed_ticket):
    ticket, owner = closed_ticket
    before = _ticket_state(ticket)
    external_id = f"<{uuid4().hex}@example.dev>"
    original = SupportTicketMessage(
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        author_user_id=owner.id,
        author_kind="user",
        source="email",
        provider="webhook",
        external_message_id=external_id,
        body="Original email",
    )
    db_session.add(original)
    db_session.flush()

    with pytest.raises(HTTPException) as caught:
        support._append(
            db_session, ticket, owner, "user", "Replay body",
            source="email", provider="webhook", external_id=external_id,
        )

    assert caught.value.status_code == 409
    assert caught.value.detail == "This provider message was already imported."
    db_session.flush()
    db_session.refresh(ticket)
    db_session.refresh(original)
    assert _ticket_state(ticket) == before
    assert [message.id for message in _ticket_messages(db_session, ticket)] == [original.id]
    assert original.body == "Original email"
    assert original.provider == "webhook"
    assert original.external_message_id == external_id


@pytest.mark.parametrize(
    ("field", "value", "expected_message"),
    [
        ("to", "support+tag@example.net", "Recipient must use support+<ticket UUID>@ the configured support domain."),
        ("to", "help+tag@example.dev", "Recipient must use support+<ticket UUID>@ the configured support domain."),
        ("to", "support@example.dev", "Recipient must use support+<ticket UUID>@ the configured support domain."),
        ("to", "support+not-a-uuid@example.dev", "Ticket recipient address is invalid."),
        ("message_id", "   ", "The inbound Message-ID is invalid."),
    ],
)
def test_inbound_rejects_bad_envelope_without_changing_ticket(
    client, db_session, closed_ticket, monkeypatch, field, value, expected_message,
):
    ticket, owner = closed_ticket
    before = _ticket_state(ticket)
    token = "support-regression-test-token"
    monkeypatch.setattr(support.settings, "INBOUND_EMAIL_WEBHOOK_SECRET", SecretStr(token))
    monkeypatch.setattr(support.settings, "SUPPORT_EMAIL", "support@example.dev")
    monkeypatch.setattr(support, "_kick_email_outbox", lambda: None)
    payload = {
        "to": f"support+{ticket.id}@example.dev",
        "from_email": owner.email,
        "text": "Follow-up from the ticket owner",
        "message_id": f"<{uuid4().hex}@example.dev>",
    }
    payload[field] = value

    response = client.post(
        "/api/v1/support/inbound/email",
        headers={"X-Aiol-Inbound-Token": token},
        json=payload,
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"] == {
        "code": "VALIDATION_ERROR",
        "message": expected_message,
    }
    db_session.flush()
    db_session.refresh(ticket)
    assert _ticket_state(ticket) == before
    assert _ticket_messages(db_session, ticket) == []
