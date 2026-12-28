import uuid

from sqlalchemy import select

from app.models.ai_agent import AiAgent
from app.services.ai_agent_service import resolve_or_discover


def _organization_id(client, headers) -> uuid.UUID:
    response = client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 200
    return uuid.UUID(response.json()["organization"]["id"])


def test_existing_agent_without_sample_captures_first_nonempty_user_agent(
    client, db_session, adapter_credential
):
    org = adapter_credential["org"]
    organization_id = _organization_id(client, org["headers"])
    user_agent = "ZorpAnalyticsCrawler/2.3 " + ("segment-" * 80)

    created = resolve_or_discover(
        db_session,
        organization_id=organization_id,
        user_agent=user_agent,
    )
    db_session.flush()
    assert created.sample_user_agent == user_agent[:400]

    created.sample_user_agent = None
    db_session.flush()

    resolved = resolve_or_discover(
        db_session,
        organization_id=organization_id,
        user_agent=user_agent,
    )

    assert resolved is created
    assert resolved.signature == created.signature
    assert resolved.sample_user_agent == user_agent[:400]
    assert len(resolved.sample_user_agent) == 400
    assert resolved.observation_count == 2

    db_session.flush()
    stored = db_session.execute(
        select(AiAgent).where(
            AiAgent.organization_id == organization_id,
            AiAgent.signature == created.signature,
        )
    ).scalar_one()
    assert stored.sample_user_agent == user_agent[:400]
