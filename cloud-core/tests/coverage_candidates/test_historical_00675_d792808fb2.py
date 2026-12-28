"""Database-backed regressions for agent network bindings and tenant isolation."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.agent_network import AgentMemoryBinding
from app.security import rate_limit
from app.workers.tasks import dispatch_email_outbox


AGENTS = "/api/v1/agent-network/agents"
PROFILES = "/api/v1/agent-network/memory-profiles"
SESSIONS = "/api/v1/agent-network/sessions"


@pytest.fixture
def make_tenant(register_org, monkeypatch):
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: None)
    monkeypatch.setattr(dispatch_email_outbox, "delay", lambda: None)

    def create():
        return register_org(email=f"owner-{uuid4().hex}@example.dev")

    return create


def _create(client, path, tenant, payload):
    response = client.post(path, headers=tenant["headers"], json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _create_agent(client, tenant):
    return _create(client, AGENTS, tenant, {"name": "Research", "agent_type": "research"})


def _create_profile(client, tenant):
    return _create(client, PROFILES, tenant, {"name": "Research Memory"})


def _assert_not_found(response):
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["error"] == {"code": "NOT_FOUND", "message": "Not found."}
    assert body["request_id"]


def test_bind_memory_updates_existing_binding_in_place(client, db_session, make_tenant):
    tenant = make_tenant()
    agent = _create_agent(client, tenant)
    profile = _create_profile(client, tenant)
    agent_url = f"{AGENTS}/{agent['id']}"
    binding_url = f"{agent_url}/memory-bindings"
    query = select(AgentMemoryBinding).where(
        AgentMemoryBinding.agent_definition_id == UUID(agent["id"]),
        AgentMemoryBinding.memory_profile_id == UUID(profile["id"]),
    )

    created = client.put(
        binding_url, headers=tenant["headers"], json={"memory_profile_id": profile["id"]}
    )
    assert created.status_code == 200, created.text
    assert created.json() == {
        "agent_id": agent["id"],
        "memory_profile_id": profile["id"],
        "access_level": "read",
    }
    original = db_session.execute(query).scalar_one()
    assert original.organization_id == UUID(tenant["organization"]["id"])
    assert original.access_level == "read"
    original_id = original.id

    updated = client.put(
        binding_url,
        headers=tenant["headers"],
        json={"memory_profile_id": profile["id"], "access_level": "write"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "agent_id": agent["id"],
        "memory_profile_id": profile["id"],
        "access_level": "write",
    }
    stored = db_session.execute(query.execution_options(populate_existing=True)).scalar_one()
    assert stored.id == original_id
    assert stored.organization_id == UUID(tenant["organization"]["id"])
    assert stored.access_level == "write"

    fetched = client.get(agent_url, headers=tenant["headers"])
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["memory_bindings"] == [
        {"memory_profile_id": profile["id"], "access_level": "write"}
    ]


@pytest.mark.parametrize("field", ["endpoint_url", "allowed_ai_accounts", "status"])
def test_patch_agent_rejects_invalid_changes_without_partial_update(client, make_tenant, field):
    tenant = make_tenant()
    agent = _create_agent(client, tenant)
    agent_url = f"{AGENTS}/{agent['id']}"
    invalid_values = {
        "endpoint_url": "file:///example",
        "allowed_ai_accounts": [str(uuid4())],
        "status": "invalid-status",
    }
    response = client.patch(
        agent_url,
        headers=tenant["headers"],
        json={"name": "Should not be saved", field: invalid_values[field]},
    )
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    if field == "status":
        assert body["error"]["message"] == "Request validation failed"
        assert any(item["loc"] == ["body", "status"] for item in body["details"])
    elif field == "endpoint_url":
        assert body["error"]["message"].startswith("Agent endpoint rejected:")
        assert "Scheme 'file' is not permitted" in body["error"]["message"]
    else:
        assert body["error"]["message"] == f"Unknown AI accounts: {invalid_values[field][0]}"

    fetched = client.get(agent_url, headers=tenant["headers"])
    assert fetched.status_code == 200, fetched.text
    for key in ("name", "endpoint_url", "allowed_ai_accounts", "status"):
        assert fetched.json()[key] == agent[key]


def test_agent_reads_and_writes_hide_cross_tenant_records(client, make_tenant):
    owner = make_tenant()
    other = make_tenant()
    agent = _create_agent(client, owner)
    own_profile = _create_profile(client, owner)
    foreign_profile = _create_profile(client, other)
    agent_url = f"{AGENTS}/{agent['id']}"
    binding_url = f"{agent_url}/memory-bindings"

    listed = client.get(AGENTS, headers=other["headers"])
    assert listed.status_code == 200, listed.text
    assert agent["id"] not in {item["id"] for item in listed.json()["items"]}
    _assert_not_found(client.get(agent_url, headers=other["headers"]))
    _assert_not_found(client.patch(agent_url, headers=other["headers"], json={"name": "Foreign edit"}))
    _assert_not_found(client.put(
        binding_url, headers=other["headers"], json={"memory_profile_id": foreign_profile["id"]}
    ))
    _assert_not_found(client.put(
        binding_url, headers=owner["headers"], json={"memory_profile_id": foreign_profile["id"]}
    ))

    created = client.put(
        binding_url, headers=owner["headers"], json={"memory_profile_id": own_profile["id"]}
    )
    assert created.status_code == 200, created.text
    fetched = client.get(agent_url, headers=owner["headers"])
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["name"] == agent["name"]
    assert fetched.json()["memory_bindings"] == [
        {"memory_profile_id": own_profile["id"], "access_level": "read"}
    ]


@pytest.mark.parametrize("with_profile", [False, True])
def test_get_session_returns_stored_context_and_hides_other_tenants(client, make_tenant, with_profile):
    owner = make_tenant()
    other = make_tenant()
    payload = {"session_key": "research-run", "goal": "Review the research backlog"}
    expected_context = None
    if with_profile:
        profile = _create_profile(client, owner)
        payload["memory_profile_id"] = profile["id"]
        expected_context = {"memory_profile_id": profile["id"]}

    session = _create(client, SESSIONS, owner, payload)
    session_url = f"{SESSIONS}/{session['id']}"
    fetched = client.get(session_url, headers=owner["headers"])
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["id"] == session["id"]
    assert body["session_key"] == payload["session_key"]
    assert body["goal"] == payload["goal"]
    assert body["status"] == "active"
    assert body["context"] == expected_context
    _assert_not_found(client.get(session_url, headers=other["headers"]))
