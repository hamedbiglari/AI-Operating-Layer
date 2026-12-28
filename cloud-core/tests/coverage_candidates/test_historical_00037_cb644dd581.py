from inspect import signature
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.api.v1.telemetry import ingest_search
from app.models.enums import AdapterScope, SearchDemandSource
from app.models.organization import Organization
from app.models.query import Query
from app.models.search_demand_event import SearchDemandEvent
from app.security.machine_identity import MachineIdentity


SEARCH_INGEST = "/api/v1/telemetry/ingest/search"


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Replace the suite-wide Redis reset for these tests. Authentication is
    # supplied through a FastAPI dependency override, so Redis is unnecessary.
    monkeypatch.setattr("app.security.rate_limit._redis_client", lambda: None)


@pytest.fixture
def search_adapter(client, db_session, monkeypatch):
    organization = Organization(name="Search integration test", slug=uuid4().hex)
    db_session.add(organization)
    db_session.commit()
    require_telemetry_write = signature(ingest_search).parameters["identity"].default.dependency

    def install_identity(site_id=None):
        identity = MachineIdentity(
            installation_id=uuid4(),
            organization_id=organization.id,
            site_id=site_id,
            credential_id=uuid4(),
            adapter_type="wordpress",
            scopes=frozenset({AdapterScope.TELEMETRY_WRITE}),
        )
        monkeypatch.setitem(
            client.app.dependency_overrides, require_telemetry_write, lambda: identity
        )
        return identity

    return install_identity


def _event(event_key, **overrides):
    return {
        "event_key": event_key,
        "occurred_at": "2026-12-19T12:00:00Z",
        "search_text": "winter boots",
        **overrides,
    }


def _stored_events(db_session, organization_id):
    return {
        row.event_key: row
        for row in db_session.scalars(
            select(SearchDemandEvent).where(
                SearchDemandEvent.organization_id == organization_id
            )
        )
    }


@pytest.mark.parametrize("site_bound", [False, True], ids=["payload-site", "adapter-site"])
def test_search_ingests_new_occurrences_and_deduplicates_retries(
    client, db_session, search_adapter, site_bound
):
    adapter_site = uuid4() if site_bound else None
    payload_site = uuid4()
    identity = search_adapter(adapter_site)
    first = _event(
        "search-first", site_id=str(payload_site), result_count=0,
        path="/search", language="en", geo_country="US",
    )
    retry = {**first, "result_count": 17, "path": "/changed"}
    second = _event("search-second", site_id=str(payload_site), language="en")

    initial = client.post(SEARCH_INGEST, json={"events": [first]})
    assert initial.status_code == 202, initial.text
    assert initial.json() == {
        "accepted": 1, "duplicates": 0, "rejected": 0,
        "agents_discovered": 0, "errors": [],
    }
    mixed = client.post(SEARCH_INGEST, json={"events": [retry, second]})
    assert mixed.status_code == 202, mixed.text
    assert mixed.json() == {
        "accepted": 1, "duplicates": 1, "rejected": 0,
        "agents_discovered": 0, "errors": [],
    }

    rows = _stored_events(db_session, identity.organization_id)
    assert set(rows) == {"search-first", "search-second"}
    stored_first, stored_second = rows["search-first"], rows["search-second"]
    expected_site = adapter_site if site_bound else payload_site
    assert stored_first.site_id == stored_second.site_id == expected_site
    assert stored_first.result_count == 0
    assert stored_second.result_count is None
    assert stored_first.path == "/search"
    assert stored_first.geo_country == "US"
    assert stored_first.demand_source == SearchDemandSource.ONSITE_SEARCH
    assert stored_first.query_id == stored_second.query_id
    canonical_query = db_session.get(Query, stored_first.query_id)
    assert canonical_query.organization_id == identity.organization_id
    assert canonical_query.query == "winter boots"
    assert canonical_query.language == "en"


def test_search_rolls_back_a_failed_write_and_processes_the_next_event(
    client, db_session, search_adapter
):
    identity = search_adapter()
    # This passes Pydantic's nonnegative check and overflows PostgreSQL INTEGER.
    bad = _event("search-overflow", search_text="failed search", result_count=2**31)
    good = _event("search-recovery", result_count=3)

    response = client.post(SEARCH_INGEST, json={"events": [bad, good]})

    assert response.status_code == 202, response.text
    assert response.json() == {
        "accepted": 1, "duplicates": 0, "rejected": 1,
        "agents_discovered": 0, "errors": ["search-overflow: DataError"],
    }
    rows = _stored_events(db_session, identity.organization_id)
    assert set(rows) == {"search-recovery"}
    assert rows["search-recovery"].result_count == 3
    assert rows["search-recovery"].site_id is None
    assert list(db_session.scalars(select(Query.query).where(
        Query.organization_id == identity.organization_id
    ))) == ["winter boots"]


@pytest.mark.parametrize(
    ("events", "location"),
    [
        ([], ["body", "events"]),
        ([_event("search-valid"), _event("search-invalid", result_count=-1)],
         ["body", "events", 1, "result_count"]),
    ],
    ids=["empty-batch", "invalid-event"],
)
def test_search_validates_batch(client, db_session, search_adapter, events, location):
    identity = search_adapter()

    response = client.post(SEARCH_INGEST, json={"events": events})

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert [error["loc"] for error in body["details"]] == [location]
    assert _stored_events(db_session, identity.organization_id) == {}
