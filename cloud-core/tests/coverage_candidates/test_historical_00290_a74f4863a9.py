"""Database-backed regressions for the privileged telemetry page-view report."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.ai_agent import AiAgent
from app.models.enums import ActorType
from app.models.page_view import PageView
from app.security import rate_limit
from app.services.telemetry_service import enforce_retention


REPORT = "/api/v1/telemetry/page-views"
PRIVILEGED_REPORT = f"{REPORT}/with-ip"
OCCURRED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the limiter's Redis-unavailable path for in-process test requests."""
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: None)


@pytest.fixture
def add_view(db_session: Session):
    def add(organization: dict, path: str, actor_type: ActorType, minute: int,
            *, agent: AiAgent | None = None, retain_address: bool = False) -> PageView:
        view = PageView(
            organization_id=UUID(organization["organization"]["id"]),
            event_key=uuid4().hex,
            path=path,
            actor_type=actor_type,
            occurred_at=OCCURRED_AT + timedelta(minutes=minute),
            ai_agent_id=agent.id if agent is not None else None,
            ip_address="203.0.113.44" if retain_address else None,
            ip_truncated="203.0.113.0/24" if retain_address else None,
            ip_retained_until=OCCURRED_AT + timedelta(days=30) if retain_address else None,
        )
        db_session.add(view)
        db_session.flush()
        return view

    return add


def test_privileged_report_sorts_and_pages_tenant_rows_with_visible_agent_signatures(
    client: TestClient, db_session: Session, register_org, add_view,
) -> None:
    owner = register_org()
    other = register_org()
    organization_id = UUID(owner["organization"]["id"])
    human_agent = AiAgent(
        organization_id=organization_id,
        signature="browser-test-signature",
        display_name="Browser",
        actor_type=ActorType.HUMAN,
    )
    crawler_agent = AiAgent(
        organization_id=organization_id,
        signature="registered-test-crawler",
        display_name="Renamed crawler",
        actor_type=ActorType.AI_CRAWLER,
    )
    db_session.add_all([human_agent, crawler_agent])
    db_session.flush()
    human = add_view(owner, "/human", ActorType.HUMAN, 1, agent=human_agent)
    crawler = add_view(owner, "/crawler", ActorType.AI_CRAWLER, 3, agent=crawler_agent)
    add_view(other, "/other-tenant", ActorType.HUMAN, 2)

    expected_rows = [(human, None), (crawler, "registered-test-crawler")]
    for offset, (view, signature) in enumerate(expected_rows):
        response = client.get(
            PRIVILEGED_REPORT,
            headers=owner["headers"],
            params={"sort_by": "occurred_at", "sort_dir": "asc", "limit": 1, "offset": offset},
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert (page["total"], page["limit"], page["offset"]) == (2, 1, offset)
        row, = page["items"]
        assert row["id"] == str(view.id)
        assert row["path"] == view.path
        assert row["actor_type"] == view.actor_type.value
        assert row["ai_agent_id"] == str(view.ai_agent_id)
        assert row["agent_signature"] == signature
        assert row["ip_address"] is None

    response = client.get(
        PRIVILEGED_REPORT, headers=owner["headers"], params={"limit": 1, "offset": 2},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "total": 2, "limit": 1, "offset": 2}


def test_expired_address_is_redacted_but_network_prefix_survives(
    client: TestClient, db_session: Session, register_org, add_view,
) -> None:
    owner = register_org()
    organization_id = UUID(owner["organization"]["id"])
    view = add_view(owner, "/retention", ActorType.HUMAN, 0, retain_address=True)
    db_session.refresh(view)
    assert str(view.ip_address) == "203.0.113.44"

    response = client.get(REPORT, headers=owner["headers"])
    assert response.status_code == 200, response.text
    row, = response.json()["items"]
    assert row["id"] == str(view.id)
    assert "ip_address" not in row
    assert row["ip_truncated"] == "203.0.113.0/24"

    assert enforce_retention(
        db_session, organization_id=organization_id, now=view.ip_retained_until,
    ) == 1
    db_session.flush()
    db_session.refresh(view)

    response = client.get(PRIVILEGED_REPORT, headers=owner["headers"])
    assert response.status_code == 200, response.text
    row, = response.json()["items"]
    assert row["id"] == str(view.id)
    assert row["ip_address"] is None
    assert row["ip_retained_until"] is None
    assert row["ip_truncated"] == "203.0.113.0/24"


def test_viewer_cannot_access_privileged_report(client: TestClient, viewer_headers) -> None:
    response = client.get(REPORT, headers=viewer_headers)
    assert response.status_code == 200, response.text

    response = client.get(PRIVILEGED_REPORT, headers=viewer_headers)
    assert response.status_code == 403, response.text
