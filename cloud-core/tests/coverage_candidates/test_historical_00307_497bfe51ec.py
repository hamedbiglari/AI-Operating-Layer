"""Regression tests for list_agents filtering branches (V2-TASK-00307)."""

import uuid

from sqlalchemy import select

from app.models.ai_agent import AiAgent
from app.models.enums import ActorType, AgentRegistrationOrigin
from app.services.ai_agent_service import list_agents


_USER_AGENTS = (
    "compatible; GPTBot/1.2; +https://openai.com/gptbot",
    "Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)",
    "ZorpAnalyticsCrawler/2.3 (+https://zorp.invalid)",
)


def _organization_id(client, headers):
    response = client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 200, response.text[:300]
    return uuid.UUID(response.json()["organization"]["id"])


def _seed_agents(client, db_session, adapter_credential):
    org_headers = adapter_credential["org"]["headers"]
    adapter_headers = adapter_credential["headers"]
    organization_id = _organization_id(client, org_headers)

    for user_agent in _USER_AGENTS:
        response = client.get(
            "/api/v1/telemetry/access-decision",
            params={"user_agent": user_agent},
            headers=adapter_headers,
        )
        assert response.status_code == 200, response.text[:300]

    agents = list(
        db_session.execute(
            select(AiAgent).where(AiAgent.organization_id == organization_id)
        ).scalars().all()
    )
    assert len(agents) >= len(_USER_AGENTS)

    actor_types = list(ActorType)
    origins = list(AgentRegistrationOrigin)
    assert len(actor_types) >= 2
    assert len(origins) >= 2

    for index, agent in enumerate(agents):
        agent.actor_type = actor_types[index % 2]
        agent.origin = origins[index % 2]
    db_session.flush()

    return organization_id, agents, actor_types, origins


def test_list_agents_filters_by_actor_type(client, db_session, adapter_credential):
    organization_id, agents, actor_types, _ = _seed_agents(
        client, db_session, adapter_credential
    )
    expected = [agent for agent in agents if agent.actor_type == actor_types[0]]

    rows, total = list_agents(
        db_session,
        organization_id=organization_id,
        actor_type=actor_types[0],
        limit=100,
    )

    assert total == len(expected)
    assert total == len(rows)
    assert rows
    assert {row.id for row in rows} == {agent.id for agent in expected}
    assert all(row.actor_type == actor_types[0] for row in rows)


def test_list_agents_filters_by_origin_and_combines_filters(
    client, db_session, adapter_credential
):
    organization_id, agents, actor_types, origins = _seed_agents(
        client, db_session, adapter_credential
    )
    expected_origin = [agent for agent in agents if agent.origin == origins[1]]

    rows, total = list_agents(
        db_session,
        organization_id=organization_id,
        origin=origins[1],
        limit=100,
    )

    assert total == len(expected_origin)
    assert total == len(rows)
    assert rows
    assert {row.id for row in rows} == {agent.id for agent in expected_origin}
    assert all(row.origin == origins[1] for row in rows)

    all_rows, all_total = list_agents(
        db_session,
        organization_id=organization_id,
        limit=100,
    )
    assert all_total == len(agents)
    assert all_total == len(all_rows)
    assert all_total > total

    combined_rows, combined_total = list_agents(
        db_session,
        organization_id=organization_id,
        actor_type=actor_types[0],
        origin=origins[1],
        limit=100,
    )
    assert combined_total == 0
    assert combined_rows == []
