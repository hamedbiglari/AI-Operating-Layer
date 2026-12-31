"""Regression tests for search demand recording (ADR-081)."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.ai_agent import AiAgent
from app.models.enums import ActorType, QuerySource, SearchDemandSource
from app.models.query_provenance import QueryProvenance
from app.models.search_demand_event import SearchDemandEvent
from app.services.search_demand_service import record_search


@pytest.fixture()
def org(register_org):
    return register_org()


def _org_id(org) -> UUID:
    return UUID(str(org["organization"]["id"]))


def _occurred_at() -> datetime:
    return datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _events_for_org(db_session, organization_id: UUID):
    return db_session.execute(
        select(SearchDemandEvent).where(
            SearchDemandEvent.organization_id == organization_id
        )
    ).scalars().all()


def _provenance_for_org(db_session, organization_id: UUID):
    return db_session.execute(
        select(QueryProvenance).where(
            QueryProvenance.organization_id == organization_id
        )
    ).scalars().all()


def test_record_search_returns_none_for_duplicate_event_key(db_session, org):
    organization_id = _org_id(org)
    event_key = f"duplicate-{uuid4()}"

    first = record_search(
        db_session,
        organization_id=organization_id,
        site_id=None,
        event_key=event_key,
        search_text="vaccine safety",
        demand_source=SearchDemandSource.ONSITE_SEARCH,
        occurred_at=_occurred_at(),
    )

    assert first is not None
    assert first.id is not None
    assert first.query_id is not None

    retry = record_search(
        db_session,
        organization_id=organization_id,
        site_id=None,
        event_key=event_key,
        search_text="different text on retry",
        demand_source=SearchDemandSource.ONSITE_SEARCH,
        occurred_at=_occurred_at(),
    )

    assert retry is None

    events = _events_for_org(db_session, organization_id)
    assert len(events) == 1
    assert events[0].id == first.id
    assert events[0].query_id == first.query_id

    provenance = _provenance_for_org(db_session, organization_id)
    assert len(provenance) == 1
    assert provenance[0].query_id == first.query_id


@pytest.mark.parametrize("search_text", ["", "   ", "\t\n"])
def test_record_search_returns_none_for_blank_search_text(
    db_session, org, search_text
):
    organization_id = _org_id(org)

    result = record_search(
        db_session,
        organization_id=organization_id,
        site_id=None,
        event_key=f"blank-{uuid4()}",
        search_text=search_text,
        demand_source=SearchDemandSource.ONSITE_SEARCH,
        occurred_at=_occurred_at(),
    )

    assert result is None
    assert _events_for_org(db_session, organization_id) == []
    assert _provenance_for_org(db_session, organization_id) == []


def test_record_search_resolves_user_agent_actor_and_records_provenance(
    db_session, org
):
    organization_id = _org_id(org)

    event = record_search(
        db_session,
        organization_id=organization_id,
        site_id=None,
        event_key=f"agent-{uuid4()}",
        search_text="  dose response evidence  ",
        demand_source=SearchDemandSource.ONSITE_SEARCH,
        occurred_at=_occurred_at(),
        user_agent="Mozilla/5.0 (compatible; AIOLRegressionBot/1.0)",
        result_count=7,
        path="/search",
        language="en",
        geo_country="IR",
    )

    assert event is not None
    assert event.id is not None
    assert event.ai_agent_id is not None
    assert event.result_count == 7
    assert event.path == "/search"
    assert event.geo_country == "IR"

    agent = db_session.get(AiAgent, event.ai_agent_id)
    assert agent is not None
    assert agent.organization_id == organization_id
    assert event.actor_type == agent.actor_type

    provenance = db_session.execute(
        select(QueryProvenance).where(
            QueryProvenance.organization_id == organization_id,
            QueryProvenance.query_id == event.query_id,
        )
    ).scalar_one()
    assert provenance.raw_query == "dose response evidence"
    assert provenance.source == QuerySource.SITE_SEARCH


def test_record_search_without_user_agent_uses_human_actor(db_session, org):
    organization_id = _org_id(org)

    event = record_search(
        db_session,
        organization_id=organization_id,
        site_id=None,
        event_key=f"human-{uuid4()}",
        search_text="clinical trial",
        demand_source=SearchDemandSource.ONSITE_SEARCH,
        occurred_at=_occurred_at(),
        user_agent=None,
    )

    assert event is not None
    assert event.actor_type == ActorType.HUMAN
    assert event.ai_agent_id is None
