"""Regression coverage for CoverageAudit freshness scope handling."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import select

from app.models.knowledge_object import KnowledgeObject
from app.services import coverage_audit_service as svc
from tests.test_knowledge_schema import _category, _topic


def _capture_last_data_update(monkeypatch, result):
    captured = []

    def fake_last_data_update(db, org, topic_ids):
        captured.append((db, org, list(topic_ids)))
        return result

    monkeypatch.setattr(svc, "last_data_update", fake_last_data_update)
    return captured


def test_freshness_topic_scope_uses_supplied_topic_and_audit_start(
    monkeypatch, client, register_org, db_session
) -> None:
    org = register_org()
    category = _category(client, org)
    topic = _topic(client, org, f"Freshness topic {uuid4().hex[:8]}", category["id"])

    updated = datetime(2026, 1, 2, tzinfo=timezone.utc)
    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    finished = datetime(2026, 1, 3, tzinfo=timezone.utc)
    good = SimpleNamespace(started_at=started, finished_at=finished)

    captured = _capture_last_data_update(monkeypatch, updated)
    org_id = uuid4()
    topic_id = UUID(topic["id"])

    result = svc._freshness(
        db_session,
        org_id,
        "topic",
        topic_id,
        None,
        good,
    )

    assert captured == [(db_session, org_id, [topic_id])]
    assert result == {
        "last_data_update": updated,
        "last_verified_audit": finished,
        "data_changed_since_audit": True,
        "note": "Last data update and last verified audit are separate facts and are never merged.",
    }


def test_freshness_topic_scope_without_topic_id_uses_empty_topic_set(
    monkeypatch, register_org, db_session
) -> None:
    org = register_org()
    assert org["headers"]
    org_id = uuid4()
    updated = datetime(2026, 1, 4, tzinfo=timezone.utc)
    captured = _capture_last_data_update(monkeypatch, updated)

    result = svc._freshness(
        db_session,
        org_id,
        "topic",
        None,
        None,
        None,
    )

    assert captured == [(db_session, org_id, [])]
    assert result["last_data_update"] == updated
    assert result["last_verified_audit"] is None
    assert result["data_changed_since_audit"] is False


def test_freshness_category_scope_queries_topics_in_org_and_category(
    monkeypatch, client, register_org, db_session
) -> None:
    org = register_org()
    category = _category(client, org)
    other_category = _category(client, org)
    first = _topic(client, org, f"Category topic A {uuid4().hex[:8]}", category["id"])
    second = _topic(client, org, f"Category topic B {uuid4().hex[:8]}", category["id"])
    excluded = _topic(client, org, f"Other topic {uuid4().hex[:8]}", other_category["id"])

    first_id = UUID(first["id"])
    org_id = db_session.execute(
        select(KnowledgeObject.organization_id).where(KnowledgeObject.id == first_id)
    ).scalar_one()

    updated = datetime(2026, 2, 1, tzinfo=timezone.utc)
    captured = _capture_last_data_update(monkeypatch, updated)
    category_id = UUID(category["id"])

    result = svc._freshness(
        db_session,
        org_id,
        "category",
        None,
        category_id,
        None,
    )

    assert len(captured) == 1
    assert captured[0][0] is db_session
    assert captured[0][1] == org_id
    assert set(captured[0][2]) == {first_id, UUID(second["id"])}
    assert UUID(excluded["id"]) not in captured[0][2]
    assert result == {
        "last_data_update": updated,
        "last_verified_audit": None,
        "data_changed_since_audit": False,
        "note": "Last data update and last verified audit are separate facts and are never merged.",
    }


def test_freshness_other_scope_uses_empty_topic_set(
    monkeypatch, register_org, db_session
) -> None:
    org = register_org()
    assert org["headers"]
    org_id = uuid4()
    updated = datetime(2026, 3, 1, tzinfo=timezone.utc)
    captured = _capture_last_data_update(monkeypatch, updated)

    result = svc._freshness(
        db_session,
        org_id,
        "organization",
        UUID("00000000-0000-0000-0000-000000000001"),
        UUID("00000000-0000-0000-0000-000000000002"),
        None,
    )

    assert captured == [(db_session, org_id, [])]
    assert result["last_data_update"] == updated
    assert result["last_verified_audit"] is None
    assert result["data_changed_since_audit"] is False
    assert result["note"] == (
        "Last data update and last verified audit are separate facts and are never merged."
    )
