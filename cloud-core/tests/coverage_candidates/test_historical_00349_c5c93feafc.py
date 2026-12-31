"""Regression tests for source_service.update_source metadata and None handling."""
from uuid import UUID

from sqlalchemy import text

from app.models.source import Source
from app.services.source_service import update_source


def _create_source(client, headers, title: str) -> dict:
    response = client.post(
        "/api/v1/sources",
        json={"source_type": "website", "title": title},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_update_source_skips_none_and_writes_metadata(client, register_org, db_session) -> None:
    org = register_org()
    created = _create_source(client, org["headers"], "Metadata source")
    source = db_session.get(Source, UUID(created["id"]))
    assert source is not None

    original_title = source.title
    metadata = {"topic": "regression", "nested": {"enabled": True}}

    updated = update_source(
        db_session,
        source=source,
        actor_user_id=source.owner_user_id,
        title=None,
        metadata=metadata,
    )

    assert updated.id == source.id
    assert updated.title == original_title
    assert updated.metadata_ == metadata

    db_session.expire_all()
    persisted = db_session.get(Source, UUID(created["id"]))
    assert persisted is not None
    assert persisted.title == original_title
    assert persisted.metadata_ == metadata

    audit = db_session.execute(
        text(
            "SELECT action, old_value->>'title', new_value->>'title' "
            "FROM audit_logs WHERE resource_id = :source_id AND action = 'source.updated'"
        ),
        {"source_id": created["id"]},
    ).one()
    assert audit == ("source.updated", original_title, original_title)
