'''Regression tests for queued vacation-support reply processing.'''

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.support_ticket import SupportTicketMessage, SupportVacation
from app.services import support_dialogue
from tests.test_support_dialogue import _finish_args, _queued_turn


@pytest.fixture
def queued_reply(db_session, register_org, monkeypatch):
    def unexpected_generation(*args, **kwargs):
        pytest.fail('This delivery should not invoke reply generation')

    monkeypatch.setattr(support_dialogue, 'generate_reply', unexpected_generation)
    ticket, user_message, placeholder, policy, config = _queued_turn(
        db_session, register_org(), language='en',
    )
    args = _finish_args(ticket, user_message, placeholder, policy, config.generation)
    return ticket, user_message, placeholder, policy, args


def test_process_missing_ticket_leaves_existing_turn_pending(db_session, queued_reply):
    ticket, _, placeholder, _, args = queued_reply
    db_session.commit()
    result = support_dialogue.process_queued_reply(
        db_session, **{**args, 'ticket_id': str(uuid4())}, task_id='delivery',
    )
    assert result == {'status': 'missing'}
    db_session.refresh(ticket)
    db_session.refresh(placeholder)
    assert ticket.status == 'waiting_on_admin'
    assert placeholder.body == support_dialogue.pending_message('en')


@pytest.mark.parametrize('placeholder_state', ['pending', 'answered', 'missing'])
def test_process_stale_generation_only_deletes_pending_placeholder(
    db_session, queued_reply, placeholder_state,
):
    ticket, user_message, placeholder, _, args = queued_reply
    placeholder_id = placeholder.id
    user_message_id = user_message.id
    original_user_body = user_message.body
    if placeholder_state == 'answered':
        placeholder.body = 'The previous reply already resolved this question.'
    elif placeholder_state == 'missing':
        db_session.delete(placeholder)
    db_session.commit()

    result = support_dialogue.process_queued_reply(
        db_session, **{**args, 'generation': args['generation'] - 1}, task_id='delivery',
    )

    assert result == {'status': 'stale'}
    db_session.refresh(ticket)
    assert ticket.status == 'waiting_on_admin'
    saved_placeholder = db_session.get(SupportTicketMessage, placeholder_id, populate_existing=True)
    if placeholder_state == 'answered':
        assert saved_placeholder is not None
        assert saved_placeholder.body == 'The previous reply already resolved this question.'
    else:
        assert saved_placeholder is None
    saved_user_message = db_session.get(SupportTicketMessage, user_message_id, populate_existing=True)
    assert saved_user_message is not None
    assert saved_user_message.body == original_user_body


def test_process_deleted_policy_makes_queued_turn_stale(db_session, queued_reply):
    ticket, user_message, placeholder, policy, args = queued_reply
    placeholder_id = placeholder.id
    user_message_id = user_message.id
    original_user_body = user_message.body
    db_session.commit()
    db_session.delete(policy)
    db_session.commit()

    config = db_session.get(SupportVacation, 1, populate_existing=True)
    assert config is not None
    assert config.enabled is True
    assert config.generation == args['generation']
    assert config.policy_id is None

    result = support_dialogue.process_queued_reply(db_session, **args, task_id='delivery')

    assert result == {'status': 'stale'}
    db_session.refresh(ticket)
    assert ticket.status == 'waiting_on_admin'
    assert db_session.get(SupportTicketMessage, placeholder_id, populate_existing=True) is None
    saved_user_message = db_session.get(SupportTicketMessage, user_message_id, populate_existing=True)
    assert saved_user_message is not None
    assert saved_user_message.body == original_user_body


@pytest.mark.parametrize(
    ('status', 'owner', 'expiry_seconds', 'result_status', 'saved_status'),
    [
        pytest.param('completed', None, None, 'handoff', 'completed', id='completed'),
        pytest.param('paused', 'other-worker', -60, 'handoff', 'completed_with_failures', id='expired'),
        pytest.param('running', 'delivery', 300, 'handoff', 'completed_with_failures', id='same-owner'),
        pytest.param('queued', None, None, 'handoff', 'completed_with_failures', id='unleased'),
        pytest.param('running', 'other-worker', 300, 'in_progress', 'running', id='live-other-owner'),
    ],
)
def test_process_existing_job_does_not_invoke_provider_again(
    db_session, queued_reply, status, owner, expiry_seconds, result_status, saved_status,
):
    ticket, user_message, placeholder, policy, args = queued_reply
    expiry = None
    if expiry_seconds is not None:
        expiry = datetime.now(timezone.utc) + timedelta(seconds=expiry_seconds)
    job = AIJob(
        organization_id=ticket.organization_id,
        policy_id=policy.id,
        job_key=f'support:{user_message.id}',
        goal='Vacation support dialogue',
        stage='support',
        status=status,
        lease_owner=owner,
        lease_expires_at=expiry,
    )
    db_session.add(job)
    db_session.commit()

    result = support_dialogue.process_queued_reply(db_session, **args, task_id='delivery')

    assert result == {'status': result_status}
    db_session.refresh(job)
    db_session.refresh(ticket)
    db_session.refresh(placeholder)
    assert job.status == saved_status
    assert ticket.status == 'waiting_on_admin'
    if result_status == 'in_progress':
        assert job.lease_owner == owner
        assert job.lease_expires_at == expiry
        assert placeholder.body == support_dialogue.pending_message('en')
    else:
        assert job.lease_owner is None
        assert job.lease_expires_at is None
        assert placeholder.body == support_dialogue.handoff_message('en')


def test_process_new_turn_persists_answer_once(db_session, queued_reply, monkeypatch):
    ticket, user_message, placeholder, policy, args = queued_reply
    expected_call = {
        'ticket_id': ticket.id,
        'message_id': user_message.id,
        'assistant_message_id': placeholder.id,
        'policy_id': policy.id,
        'answers': [],
        'task_id': 'delivery',
    }
    calls = []

    def generate_reply(db, *, ticket, message_id, assistant_message_id, policy_id, answers, task_id):
        assert db is db_session
        calls.append({
            'ticket_id': ticket.id,
            'message_id': message_id,
            'assistant_message_id': assistant_message_id,
            'policy_id': policy_id,
            'answers': answers,
            'task_id': task_id,
        })
        return '  Please retry the import.  '

    monkeypatch.setattr(support_dialogue, 'generate_reply', generate_reply)
    db_session.commit()

    assert support_dialogue.process_queued_reply(db_session, **args, task_id='delivery') == {
        'status': 'answered',
    }
    assert support_dialogue.process_queued_reply(db_session, **args, task_id='redelivery') == {
        'status': 'stale',
    }
    assert calls == [expected_call]
    db_session.refresh(ticket)
    assert ticket.status == 'waiting_on_user'
    replies = db_session.scalars(
        select(SupportTicketMessage).where(
            SupportTicketMessage.ticket_id == ticket.id,
            SupportTicketMessage.author_kind == 'assistant',
        )
    ).all()
    assert [(reply.id, reply.body) for reply in replies] == [(placeholder.id, 'Please retry the import.')]


def test_process_missing_policy_row_skips_job_lookup_and_generates_reply(
    db_session, queued_reply, monkeypatch,
):
    ticket, user_message, placeholder, policy, args = queued_reply
    original_get = db_session.get
    policy_lookups = {'count': 0}

    def fake_get(entity, ident, **kwargs):
        if entity is AIRoutingPolicy and policy_lookups['count'] == 0:
            policy_lookups['count'] += 1
            return None
        return original_get(entity, ident, **kwargs)

    monkeypatch.setattr(db_session, 'get', fake_get)
    expected_call = {
        'ticket_id': ticket.id,
        'message_id': user_message.id,
        'assistant_message_id': placeholder.id,
        'policy_id': policy.id,
        'answers': [],
        'task_id': 'delivery',
    }
    calls = []

    def generate_reply(db, *, ticket, message_id, assistant_message_id, policy_id, answers, task_id):
        assert db is db_session
        calls.append({
            'ticket_id': ticket.id,
            'message_id': message_id,
            'assistant_message_id': assistant_message_id,
            'policy_id': policy_id,
            'answers': answers,
            'task_id': task_id,
        })
        return 'Answer without routing policy.'

    monkeypatch.setattr(support_dialogue, 'generate_reply', generate_reply)
    db_session.commit()

    result = support_dialogue.process_queued_reply(db_session, **args, task_id='delivery')

    assert result == {'status': 'answered'}
    assert policy_lookups['count'] == 1
    assert calls == [expected_call]
    db_session.refresh(ticket)
    db_session.refresh(placeholder)
    assert ticket.status == 'waiting_on_user'
    assert placeholder.body == 'Answer without routing policy.'
