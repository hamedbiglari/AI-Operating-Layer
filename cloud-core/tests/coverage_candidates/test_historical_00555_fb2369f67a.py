import uuid

from app.models.enums import AccessDecision, AccessPurpose, AccessTier, ActorType
from app.services import access_policy_service


def _organization_id(client, headers: dict) -> uuid.UUID:
    response = client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 200
    return uuid.UUID(response.json()["organization"]["id"])


def test_evaluate_without_agent_skips_agent_candidates_and_matches_type_purpose_rule(
    client, adapter_credential, db_session
) -> None:
    org = adapter_credential["org"]
    response = client.put(
        "/api/v1/telemetry/access-policies",
        json={"actor_type": "ai_crawler", "purpose": "training", "tier": "free"},
        headers=org["headers"],
    )
    assert response.status_code == 200

    result = access_policy_service.evaluate(
        db_session,
        organization_id=_organization_id(client, org["headers"]),
        agent_id=None,
        actor_type=ActorType.AI_CRAWLER,
        purpose=AccessPurpose.TRAINING,
    )

    assert result.decision == AccessDecision.ALLOWED
    assert result.tier == AccessTier.FREE
    assert result.matched_policy_id is not None
    assert result.http_status == 200


def test_evaluate_without_agent_returns_not_configured_when_no_type_rule_matches(
    client, adapter_credential, db_session
) -> None:
    org = adapter_credential["org"]

    result = access_policy_service.evaluate(
        db_session,
        organization_id=_organization_id(client, org["headers"]),
        agent_id=None,
        actor_type=ActorType.AI_USER_AGENT,
        purpose=AccessPurpose.PREVIEW,
    )

    assert result.decision == AccessDecision.NOT_CONFIGURED
    assert result.tier == AccessTier.UNSET
    assert result.matched_policy_id is None
    assert result.http_status == 200
