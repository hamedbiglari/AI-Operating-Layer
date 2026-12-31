"""Regression coverage for AgentExecutionService.handoff.

The tests exercise the public agent-network API with the project's real database
fixtures and the internal TEST_PROVIDER account setup. They pin the completed-task
handoff path, the running-task transition path, and rejection of an illegal
handoff status.
"""
import uuid

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.integrations.llm import test_provider
from app.models.agent_network import AgentHandoff, AgentMessage, AgentTask

N = "/api/v1/agent-network"
C = "/api/v1/ai-center"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "AI_CREDENTIAL_KEY", SecretStr(Fernet.generate_key().decode()))
    monkeypatch.setenv("TEST_PROVIDER_ENABLED", "1")
    test_provider.reset_counters()


def _ok(response, codes=(200, 201)):
    assert response.status_code in codes, f"{response.status_code} {response.text[:300]}"
    return response.json()


def _world(client, org, script_a="test:ok", script_b="test:ok"):
    headers = org["headers"]
    provider = _ok(client.post(f"{C}/providers", headers=headers, json={
        "name": f"TEST_PROVIDER {uuid.uuid4().hex[:4]}",
        "adapter_key": "test_provider",
    }))
    accounts = []
    for label, script in (("acct-A", script_a), ("acct-B", script_b)):
        account = _ok(client.post(f"{C}/accounts", headers=headers, json={
            "provider_id": provider["id"],
            "label": label,
        }))
        _ok(client.put(f"{C}/accounts/{account['id']}/credential", headers=headers, json={
            "secret": f"{script}#{uuid.uuid4().hex[:6]}",
        }))
        accounts.append(account)
    policy = _ok(client.post(f"{C}/routing-policies", headers=headers, json={
        "name": f"p-{uuid.uuid4().hex[:6]}",
        "mode": "manual_chain",
        "steps": [{"account_id": account["id"], "model": "test-model"} for account in accounts],
    }))
    memory_profile = _ok(client.post(f"{N}/memory-profiles", headers=headers, json={
        "name": f"Research Memory {uuid.uuid4().hex[:4]}",
    }))
    research_agent = _ok(client.post(f"{N}/agents", headers=headers, json={
        "name": "Research Agent",
        "agent_type": "research",
        "capabilities": ["research"],
        "allowed_ai_accounts": [accounts[0]["id"]],
    }))
    evidence_agent = _ok(client.post(f"{N}/agents", headers=headers, json={
        "name": "Evidence Agent",
        "agent_type": "evidence",
        "capabilities": ["evidence_analysis"],
        "allowed_ai_accounts": [accounts[1]["id"]],
    }))
    for agent in (research_agent, evidence_agent):
        _ok(client.put(f"{N}/agents/{agent['id']}/memory-bindings", headers=headers, json={
            "memory_profile_id": memory_profile["id"],
            "access_level": "write",
        }))
    session = _ok(client.post(f"{N}/sessions", headers=headers, json={
        "session_key": f"s-{uuid.uuid4().hex[:6]}",
        "goal": "Analyze source X",
        "memory_profile_id": memory_profile["id"],
    }))
    return {
        "h": headers,
        "accts": accounts,
        "pol": policy,
        "mem": memory_profile,
        "ra": research_agent,
        "ev": evidence_agent,
        "s": session,
    }


def _create_task(client, world, task_type="research", task_key="analyze-x"):
    return _ok(client.post(
        f"{N}/sessions/{world['s']['id']}/tasks",
        headers=world["h"],
        json={"task_type": task_type, "task_key": task_key},
    ))


def _handoff(client, world, task_id, reason="task_complete"):
    return client.post(
        f"{N}/sessions/{world['s']['id']}/tasks/{task_id}/handoff",
        headers=world["h"],
        json={
            "from_agent_id": world["ra"]["id"],
            "to_agent_id": world["ev"]["id"],
            "reason": reason,
        },
    )


def test_handoff_completed_task_persists_package_and_keeps_completed_status(
    client, db_session, funded_register_org
):
    world = _world(client, funded_register_org())
    task_json = _create_task(client, world)
    run_result = _ok(client.post(
        f"{N}/sessions/{world['s']['id']}/tasks/{task_json['id']}/run",
        headers=world["h"],
        json={
            "agent_id": world["ra"]["id"],
            "routing_policy_id": world["pol"]["id"],
            "prompt": "Analyze source X",
        },
    ))
    assert run_result["status"] == "completed"

    handoff_json = _ok(_handoff(client, world, task_json["id"], reason="evidence_ready"))
    assert handoff_json["working_memory_id"]

    handoff = db_session.get(AgentHandoff, uuid.UUID(handoff_json["id"]))
    assert handoff is not None
    assert handoff.status == "pending"
    assert handoff.reason == "evidence_ready"
    assert handoff.session_id == uuid.UUID(world["s"]["id"])
    assert str(handoff.from_agent_id) == world["ra"]["id"]
    assert str(handoff.to_agent_id) == world["ev"]["id"]

    package = handoff.package
    assert package["session_key"] == world["s"]["session_key"]
    assert package["task_id"] == task_json["id"]
    assert package["goal"] == "Analyze source X"
    assert package["completed_work"] == "research"
    assert package["findings"] == run_result["findings"]
    assert package["previous_ai_execution_ids"] == run_result["ai_execution_ids"]
    assert package["from_agent_id"] == world["ra"]["id"]
    assert package["to_agent_id"] == world["ev"]["id"]
    assert package["handoff_reason"] == "evidence_ready"
    assert package["memory_profile_id"] == world["mem"]["id"]

    task = db_session.get(AgentTask, uuid.UUID(task_json["id"]))
    assert task.status == "completed"

    messages = db_session.scalars(
        select(AgentMessage).where(
            AgentMessage.session_id == uuid.UUID(world["s"]["id"]),
            AgentMessage.task_id == uuid.UUID(task_json["id"]),
        )
    ).all()
    handoff_messages = [message for message in messages if message.message_type == "handoff"]
    assert len(handoff_messages) == 1
    assert handoff_messages[0].payload_reference == {"handoff_id": handoff_json["id"]}
    assert handoff_messages[0].memory_references == [handoff_json["working_memory_id"]]
    assert handoff_messages[0].status == "sent"


def test_handoff_running_task_transitions_to_handed_off(
    client, db_session, funded_register_org
):
    world = _world(client, funded_register_org())
    task_json = _create_task(client, world)

    task = db_session.get(AgentTask, uuid.UUID(task_json["id"]))
    task.status = "running"
    db_session.commit()

    handoff_json = _ok(_handoff(client, world, task_json["id"], reason="stage_complete"))
    db_session.expire_all()

    task = db_session.get(AgentTask, uuid.UUID(task_json["id"]))
    assert task.status == "handed_off"

    handoff = db_session.get(AgentHandoff, uuid.UUID(handoff_json["id"]))
    assert handoff is not None
    assert handoff.status == "pending"
    assert handoff.reason == "stage_complete"
    assert handoff.package["previous_ai_execution_ids"] == []
    assert handoff.package["task_id"] == task_json["id"]


def test_handoff_rejects_created_task_without_creating_handoff(
    client, db_session, funded_register_org
):
    world = _world(client, funded_register_org())
    task_json = _create_task(client, world)
    session_id = uuid.UUID(world["s"]["id"])

    before = db_session.scalars(
        select(AgentHandoff).where(AgentHandoff.session_id == session_id)
    ).all()

    try:
        response = _handoff(client, world, task_json["id"])
    except Exception as exc:
        assert "cannot hand off a task in status created" in str(exc)
    else:
        assert response.status_code >= 400

    db_session.expire_all()
    after = db_session.scalars(
        select(AgentHandoff).where(AgentHandoff.session_id == session_id)
    ).all()
    assert len(after) == len(before)

    task = db_session.get(AgentTask, uuid.UUID(task_json["id"]))
    assert task.status == "created"
