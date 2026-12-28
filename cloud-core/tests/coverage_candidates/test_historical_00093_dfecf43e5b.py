"""Regression coverage for dispatch and fallback of vacation support replies."""

import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.api.v1 import support
from app.models.ai_center import AIRoutingPolicy
from app.models.support_ticket import SupportTicket, SupportTicketMessage, SupportVacation
from app.models.user import User
from app.services import support_dialogue
from app.workers import tasks


@pytest.fixture
def queued_turn(db_session, register_org):
    owner = register_org()
    user = db_session.get(User, UUID(owner['user']['id']))
    policy = AIRoutingPolicy(
        organization_id=user.organization_id,
        name=f'support-{uuid4()}',
        mode='manual_single',
    )
    db_session.add(policy)
    db_session.flush()

    config = db_session.get(SupportVacation, 1)
    if config is None:
        config = SupportVacation(id=1)
        db_session.add(config)
    config.enabled = True
    config.answers = []
    config.generation = 1
    config.policy_id = policy.id

    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    ticket = SupportTicket(
        organization_id=user.organization_id,
        user_id=user.id,
        subject='Import problem',
        category='technical',
        priority='normal',
        status='waiting_on_admin',
        language='en',
        last_message_at=now,
    )
    db_session.add(ticket)
    db_session.flush()
    incoming = SupportTicketMessage(
        organization_id=user.organization_id,
        ticket_id=ticket.id,
        author_user_id=user.id,
        author_kind='user',
        source='dashboard',
        body='Can you help me import this file?',
        created_at=now - timedelta(seconds=1),
    )
    pending = SupportTicketMessage(
        organization_id=user.organization_id,
        ticket_id=ticket.id,
        author_kind='assistant',
        source='dashboard',
        body=support_dialogue.pending_message('en'),
        created_at=now,
    )
    db_session.add_all([incoming, pending])
    db_session.flush()
    payload = {
        'ticket_id': str(ticket.id),
        'user_message_id': str(incoming.id),
        'assistant_message_id': str(pending.id),
        'generation': config.generation,
        'policy_id': str(policy.id),
    }
    db_session.commit()
    return ticket, incoming, pending, payload, owner['user']['email']


def test_kick_support_dialogue_enqueues_and_leaves_reply_pending(db_session, queued_turn, monkeypatch):
    ticket, _, pending, payload, _ = queued_turn
    delay = Mock()
    monkeypatch.setattr(tasks.run_support_vacation_dialogue, 'delay', delay)

    support._kick_support_dialogue(db_session, payload)

    delay.assert_called_once_with(**payload)
    db_session.refresh(pending)
    db_session.refresh(ticket)
    assert pending.body == support_dialogue.pending_message('en')
    assert ticket.status == 'waiting_on_admin'


def test_kick_support_dialogue_persists_handoff_on_broker_failure(
    db_session, queued_turn, monkeypatch, caplog
):
    ticket, incoming, pending, payload, _ = queued_turn
    previous_activity = ticket.last_message_at
    incoming_body = incoming.body
    delay = Mock(side_effect=ConnectionError('test broker unavailable'))
    monkeypatch.setattr(tasks.run_support_vacation_dialogue, 'delay', delay)

    with caplog.at_level(logging.ERROR, logger=support.__name__):
        support._kick_support_dialogue(db_session, payload)

    delay.assert_called_once_with(**payload)
    db_session.refresh(ticket)
    db_session.refresh(incoming)
    db_session.refresh(pending)
    assert pending.body == support_dialogue.handoff_message('en')
    assert ticket.status == 'waiting_on_admin'
    assert ticket.last_message_at == pending.created_at
    assert ticket.last_message_at > previous_activity
    assert incoming.body == incoming_body
    assert f'Could not enqueue vacation support dialogue for ticket {ticket.id}' in caplog.messages


def test_kick_support_dialogue_rolls_back_failed_handoff(
    db_session, queued_turn, monkeypatch, caplog
):
    ticket, incoming, pending, payload, _ = queued_turn
    before_activity = ticket.last_message_at
    before_body = pending.body
    incoming_body = incoming.body
    delay = Mock(side_effect=ConnectionError('test broker unavailable'))
    monkeypatch.setattr(tasks.run_support_vacation_dialogue, 'delay', delay)

    def fail_audit(session, **fields):
        assert fields['action'] == 'support_ticket.vacation_assistant_handoff'
        session.flush()
        raise RuntimeError('test audit write failure')

    monkeypatch.setattr(support_dialogue, 'record_audit_log', fail_audit)

    with caplog.at_level(logging.ERROR, logger=support.__name__):
        support._kick_support_dialogue(db_session, payload)

    delay.assert_called_once_with(**payload)
    error = next(
        record for record in caplog.records
        if record.getMessage() == f'Could not finalize vacation support handoff for ticket {ticket.id}'
    )
    assert isinstance(error.exc_info[1], RuntimeError)
    assert str(error.exc_info[1]) == 'test audit write failure'
    db_session.refresh(ticket)
    db_session.refresh(incoming)
    db_session.refresh(pending)
    assert ticket.last_message_at == before_activity
    assert ticket.status == 'waiting_on_admin'
    assert pending.body == before_body
    assert incoming.body == incoming_body


@pytest.mark.parametrize(
    ('field', 'value', 'expected_message'),
    [
        ('to', 'support+tag@example.net', 'Recipient must use support+<ticket UUID>@ the configured support domain.'),
        ('to', 'help+tag@example.dev', 'Recipient must use support+<ticket UUID>@ the configured support domain.'),
        ('to', 'support@example.dev', 'Recipient must use support+<ticket UUID>@ the configured support domain.'),
        ('to', 'support+not-a-uuid@example.dev', 'Ticket recipient address is invalid.'),
        ('message_id', '   ', 'The inbound Message-ID is invalid.'),
    ],
)
def test_inbound_rejects_bad_envelope_without_changing_ticket(
    client, db_session, queued_turn, monkeypatch, field, value, expected_message
):
    ticket, incoming, pending, _, owner_email = queued_turn
    before_status = ticket.status
    before_activity = ticket.last_message_at
    expected_messages = {incoming.id: incoming.body, pending.id: pending.body}
    token = 'test-inbound-token'
    monkeypatch.setattr(support.settings, 'INBOUND_EMAIL_WEBHOOK_SECRET', SecretStr(token))
    monkeypatch.setattr(support.settings, 'SUPPORT_EMAIL', 'support@example.dev')
    delay = Mock()
    monkeypatch.setattr(tasks.run_support_vacation_dialogue, 'delay', delay)
    monkeypatch.setattr(tasks.dispatch_email_outbox, 'delay', Mock())
    envelope = {
        'to': f'support+{ticket.id}@example.dev',
        'from_email': owner_email,
        'message_id': '<test-reply@example.dev>',
        'text': 'Follow-up to my import problem.',
    }
    envelope[field] = value

    response = client.post(
        '/api/v1/support/inbound/email',
        headers={'X-Aiol-Inbound-Token': token},
        json=envelope,
    )

    assert response.status_code == 422, response.text
    assert response.json()['error']['message'] == expected_message
    delay.assert_not_called()
    db_session.refresh(ticket)
    assert ticket.status == before_status
    assert ticket.last_message_at == before_activity
    rows = db_session.execute(
        select(SupportTicketMessage.id, SupportTicketMessage.body)
        .where(SupportTicketMessage.ticket_id == ticket.id)
    )
    assert {message_id: body for message_id, body in rows} == expected_messages
