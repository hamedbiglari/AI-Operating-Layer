"""Database regression tests for the dashboard's telemetry health indicator."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.api.v1 import telemetry
from app.core.config import settings
from app.models.access_policy import AccessPolicy
from app.models.ai_agent import AiAgent
from app.models.content_view_daily import ContentViewDaily
from app.models.enums import AccessTier, ActorType
from app.models.organization import Organization
from app.models.page_view import PageView
from app.models.user import User
from app.security import rate_limit


@pytest.fixture
def organizations(db_session):
    owner_org = Organization(name="Telemetry owner", slug=f"telemetry-{uuid4().hex}")
    other_org = Organization(name="Other tenant", slug=f"telemetry-{uuid4().hex}")
    db_session.add_all([owner_org, other_org])
    db_session.flush()
    return owner_org, other_org


def test_health_counts_cutoff_rollup_and_agent_decision(db_session, organizations, monkeypatch):
    owner_org, other_org = organizations
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    cutoff = now - timedelta(hours=24)
    latest_event = now - timedelta(minutes=10)
    latest_rollup = now - timedelta(minutes=5)
    monkeypatch.setattr(telemetry, "utcnow", lambda: now)
    monkeypatch.setattr(rate_limit, "redis_available", lambda: True)

    db_session.add_all([
        PageView(
            organization_id=org.id,
            event_key=uuid4().hex,
            path="/article",
            actor_type=ActorType.HUMAN,
            occurred_at=occurred_at,
        )
        for org, occurred_at in (
            (owner_org, cutoff - timedelta(microseconds=1)),
            (owner_org, cutoff),
            (owner_org, latest_event),
            (other_org, now),
        )
    ])
    db_session.add_all([
        ContentViewDaily(
            organization_id=org.id,
            path=path,
            view_date=recomputed_at.date(),
            recomputed_at=recomputed_at,
        )
        for org, path, recomputed_at in (
            (owner_org, "/older", now - timedelta(days=1)),
            (owner_org, "/article", latest_rollup),
            (other_org, "/article", now),
        )
    ])

    agents = {}
    for org, signature, actor_type, count in (
        (owner_org, "no-policy", ActorType.AI_CRAWLER, 1),
        (owner_org, "unset", ActorType.AI_CRAWLER, 2),
        (owner_org, "decided", ActorType.AI_CRAWLER, 3),
        (owner_org, "unobserved", ActorType.AI_CRAWLER, 0),
        (owner_org, "human", ActorType.HUMAN, 1),
        (other_org, "other-tenant", ActorType.AI_CRAWLER, 1),
    ):
        agents[signature] = AiAgent(
            organization_id=org.id,
            signature=signature,
            display_name=signature,
            actor_type=actor_type,
            observation_count=count,
        )
    db_session.add_all(agents.values())
    db_session.flush()
    db_session.add_all([
        AccessPolicy(organization_id=owner_org.id, agent_id=agents["unset"].id, tier=AccessTier.UNSET),
        AccessPolicy(organization_id=owner_org.id, agent_id=agents["decided"].id, tier=AccessTier.FREE),
        AccessPolicy(organization_id=owner_org.id, actor_type=ActorType.AI_CRAWLER, tier=AccessTier.FREE),
    ])
    db_session.flush()

    health = telemetry.telemetry_health(current_user=User(organization_id=owner_org.id), db=db_session)

    assert health.telemetry_events_last_24h == 2
    assert health.last_event_at == latest_event
    assert health.last_rollup_at == latest_rollup
    assert health.agents_awaiting_decision == 2
    assert health.core_reachable is True
    assert health.api_version == telemetry.TELEMETRY_API_VERSION
    assert health.core_version == settings.CORE_VERSION
    assert (health.database, health.redis, health.rate_limiting, health.overall) == ("ok", "ok", "ok", "ok")


@pytest.mark.parametrize(
    "redis_result, probe_fails, expected_database, expected_redis, expected_limiter, expected_overall",
    [
        pytest.param(True, False, "ok", "ok", "ok", "ok", id="healthy"),
        pytest.param(False, False, "ok", "degraded", "degraded", "degraded", id="redis-unavailable"),
        pytest.param(None, False, "ok", "unknown", "degraded", "degraded", id="redis-probe-raises"),
        pytest.param(True, True, "failed", "ok", "ok", "failed", id="database-probe-raises"),
        pytest.param(False, True, "failed", "degraded", "degraded", "failed", id="database-failure-takes-precedence"),
    ],
)
def test_health_reports_dependency_states(
    db_session, organizations, monkeypatch, redis_result, probe_fails,
    expected_database, expected_redis, expected_limiter, expected_overall,
):
    def redis_probe():
        if redis_result is None:
            raise RuntimeError("Injected Redis availability error")
        return redis_result

    monkeypatch.setattr(rate_limit, "redis_available", redis_probe)

    failed_probes = []
    if probe_fails:
        probe = select(func.count()).select_from(PageView).where(PageView.id.is_(None))
        dialect = db_session.get_bind().dialect
        probe_sql = str(probe.compile(dialect=dialect))
        execute = db_session.execute

        def execute_with_probe_failure(statement, *args, **kwargs):
            # Comparing ORM expression trees can traverse Mapper annotations.
            if str(statement.compile(dialect=dialect)) == probe_sql:
                failed_probes.append(statement)
                raise RuntimeError("Injected standalone database probe error")
            return execute(statement, *args, **kwargs)

        monkeypatch.setattr(db_session, "execute", execute_with_probe_failure)

    owner_org, _ = organizations
    health = telemetry.telemetry_health(current_user=User(organization_id=owner_org.id), db=db_session)

    assert len(failed_probes) == int(probe_fails)
    assert health.core_reachable is True
    assert health.database == expected_database
    assert health.redis == expected_redis
    assert health.rate_limiting == expected_limiter
    assert health.overall == expected_overall
    assert health.telemetry_events_last_24h == 0
    assert health.last_event_at is None
    assert health.last_rollup_at is None
    assert health.agents_awaiting_decision == 0
