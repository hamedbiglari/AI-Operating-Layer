from datetime import datetime, timezone
from unittest.mock import create_autospec
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent_network import (
    AgentDefinition,
    AgentHandoff,
    AgentMemoryBinding,
    AgentMessage,
    AgentTask,
)
from app.models.audit_log import AuditLog
from app.services.agent_execution_service import (
    AgentExecutionService,
    IllegalTransition,
    MemoryAccessDenied,
)


@pytest.fixture
def db():
    return create_autospec(Session, instance=True, spec_set=True)


@pytest.fixture
def service(db):
    return AgentExecutionService(db, uuid4(), user_id=uuid4())


def assert_single_select(db, expected):
    db.execute.assert_called_once()
    statement, = db.execute.call_args.args
    assert statement.compare(expected)


def assert_current_utc_time(value, before):
    assert value is not None
    assert value.tzinfo is timezone.utc
    assert before <= value <= datetime.now(timezone.utc)


@pytest.mark.parametrize('found', [True, False], ids=['owned', 'no-tenant-match'])
def test_agent_lookup_is_scoped_to_its_tenant(service, db, found):
    agent_id = uuid4()
    agent = AgentDefinition(id=agent_id, organization_id=service.org)
    db.execute.return_value.scalar_one_or_none.return_value = agent if found else None

    if found:
        assert service._agent(agent_id) is agent
    else:
        with pytest.raises(LookupError, match='^agent not found in this tenant$'):
            service._agent(agent_id)

    assert_single_select(db, select(AgentDefinition).where(
        AgentDefinition.id == agent_id,
        AgentDefinition.organization_id == service.org,
    ))
    db.commit.assert_not_called()


def test_require_memory_without_a_profile_needs_no_lookup(service, db):
    assert service.require_memory(uuid4(), None) is None
    assert db.mock_calls == []


@pytest.mark.parametrize('access_level', ['read', 'write', 'admin'])
def test_require_memory_accepts_exact_or_higher_access(service, db, access_level):
    agent_id, profile_id = uuid4(), uuid4()
    db.execute.return_value.scalar_one_or_none.return_value = AgentMemoryBinding(
        organization_id=service.org,
        agent_definition_id=agent_id,
        memory_profile_id=profile_id,
        access_level=access_level,
    )

    assert service.require_memory(agent_id, profile_id) is None

    assert_single_select(db, select(AgentMemoryBinding).where(
        AgentMemoryBinding.organization_id == service.org,
        AgentMemoryBinding.agent_definition_id == agent_id,
        AgentMemoryBinding.memory_profile_id == profile_id,
    ))
    db.add.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize('access_level', [None, 'read'], ids=['unbound', 'insufficient'])
def test_require_memory_commits_audit_before_raising(service, db, access_level):
    agent_id, profile_id = uuid4(), uuid4()
    binding = None if access_level is None else AgentMemoryBinding(access_level=access_level)
    db.execute.return_value.scalar_one_or_none.return_value = binding

    def check_audit_at_commit():
        db.add.assert_called_once()
        entry, = db.add.call_args.args
        assert isinstance(entry, AuditLog)
        assert entry.organization_id == service.org
        assert entry.user_id is None
        assert entry.action == 'agent.memory_access_denied'
        assert entry.resource_type == 'memory_profile'
        assert entry.resource_id == profile_id
        assert entry.new_value == {'agent_id': str(agent_id), 'required': 'write'}
        db.flush.assert_called_once_with()

    db.commit.side_effect = check_audit_at_commit

    with pytest.raises(MemoryAccessDenied) as error:
        service.require_memory(agent_id, profile_id, 'write')

    assert str(error.value) == f'agent {agent_id} has no write access to memory profile {profile_id}'
    db.commit.assert_called_once_with()


@pytest.mark.parametrize('status', ['pending', 'created', 'blocked'])
def test_queue_accepts_legacy_pending_new_and_retryable_tasks(service, db, status):
    task = AgentTask(id=uuid4(), status=status)

    def check_state_at_flush():
        assert task.status == 'queued'

    db.flush.side_effect = check_state_at_flush

    assert service.queue(task) is None

    assert task.status == 'queued'
    assert task.started_at is None
    assert task.completed_at is None
    db.flush.assert_called_once_with()
    db.commit.assert_not_called()


@pytest.mark.parametrize('status', ['queued', 'running', 'cancelled'])
def test_queue_rejects_illegal_transitions_without_flushing(service, db, status):
    task = AgentTask(id=uuid4(), status=status)

    with pytest.raises(IllegalTransition) as error:
        service.queue(task)

    assert str(error.value) == f'agent task {task.id}: {status} → queued is not allowed'
    assert task.status == status
    assert db.mock_calls == []


@pytest.fixture
def handoff(service):
    return AgentHandoff(
        id=uuid4(),
        organization_id=service.org,
        to_agent_id=uuid4(),
        package={},
        status='pending',
    )


def test_accept_handoff_without_message_still_commits_acceptance(service, db, handoff):
    db.execute.return_value.scalar_one_or_none.return_value = None
    before = datetime.now(timezone.utc)

    def check_state_at_commit():
        assert handoff.status == 'accepted'
        assert_current_utc_time(handoff.accepted_at, before)
        assert handoff.completed_at is None

    db.commit.side_effect = check_state_at_commit

    assert service.accept_handoff(handoff, handoff.to_agent_id) is None

    assert_single_select(db, select(AgentMessage).where(
        AgentMessage.organization_id == service.org,
        AgentMessage.message_type == 'handoff',
        AgentMessage.payload_reference['handoff_id'].as_string() == str(handoff.id),
    ))
    db.commit.assert_called_once_with()


def test_accept_handoff_with_bound_profile_acknowledges_message(service, db, handoff):
    profile_id = uuid4()
    handoff.package = {'memory_profile_id': str(profile_id)}
    binding = AgentMemoryBinding(access_level='write')
    message = AgentMessage(status='sent')
    db.execute.return_value.scalar_one_or_none.side_effect = [binding, message]
    before = datetime.now(timezone.utc)

    assert service.accept_handoff(handoff, handoff.to_agent_id) is None

    assert handoff.status == 'accepted'
    assert_current_utc_time(handoff.accepted_at, before)
    assert handoff.completed_at is None
    assert message.status == 'acknowledged'
    assert_current_utc_time(message.acknowledged_at, handoff.accepted_at)
    statements = [call.args[0] for call in db.execute.call_args_list]
    assert len(statements) == 2
    assert statements[0].compare(select(AgentMemoryBinding).where(
        AgentMemoryBinding.organization_id == service.org,
        AgentMemoryBinding.agent_definition_id == handoff.to_agent_id,
        AgentMemoryBinding.memory_profile_id == profile_id,
    ))
    assert statements[1].compare(select(AgentMessage).where(
        AgentMessage.organization_id == service.org,
        AgentMessage.message_type == 'handoff',
        AgentMessage.payload_reference['handoff_id'].as_string() == str(handoff.id),
    ))
    db.commit.assert_called_once_with()


def test_accept_handoff_rejects_another_agent_before_accessing_db(service, db, handoff):
    with pytest.raises(PermissionError, match='^only the addressed agent can accept a handoff$'):
        service.accept_handoff(handoff, uuid4())

    assert handoff.status == 'pending'
    assert handoff.accepted_at is None
    assert db.mock_calls == []


def test_accept_handoff_denied_memory_leaves_it_pending(service, db, handoff):
    profile_id = uuid4()
    handoff.package = {'memory_profile_id': str(profile_id)}
    db.execute.return_value.scalar_one_or_none.return_value = None

    with pytest.raises(MemoryAccessDenied) as error:
        service.accept_handoff(handoff, handoff.to_agent_id)

    assert str(error.value) == f'agent {handoff.to_agent_id} has no read access to memory profile {profile_id}'
    assert handoff.status == 'pending'
    assert handoff.accepted_at is None
    assert_single_select(db, select(AgentMemoryBinding).where(
        AgentMemoryBinding.organization_id == service.org,
        AgentMemoryBinding.agent_definition_id == handoff.to_agent_id,
        AgentMemoryBinding.memory_profile_id == profile_id,
    ))
    db.commit.assert_called_once_with()


def test_complete_handoff_records_completion_and_preserves_acceptance(service, db, handoff):
    accepted_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    handoff.status = 'accepted'
    handoff.accepted_at = accepted_at
    before = datetime.now(timezone.utc)

    def check_state_at_commit():
        assert handoff.status == 'completed'
        assert_current_utc_time(handoff.completed_at, before)
        assert handoff.accepted_at == accepted_at

    db.commit.side_effect = check_state_at_commit

    assert service.complete_handoff(handoff) is None

    db.commit.assert_called_once_with()
