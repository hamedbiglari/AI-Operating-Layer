from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.entity_alias_event import EntityAliasEvent
from app.services.entity_alias_service import record_merge_inheritance
from tests.test_knowledge_schema import _topic
from tests.test_knowledge_tenant_isolation import _create_entity


@pytest.fixture
def merged_entities(client, register_org):
    org = register_org()
    headers = org["headers"]
    ko = _topic(client, org, "Tea")
    target = _create_entity(client, headers, ko["id"], "Current name")
    source = _create_entity(client, headers, ko["id"], "Legacy name")
    preview = client.get(f"/api/v1/entities/{source['id']}/merge-preview", headers=headers,
                         params={"target_entity_id": target["id"]})
    assert preview.status_code == 200 and preview.json()["mergeable"]
    merge = client.post(f"/api/v1/entities/{source['id']}/merge", headers=headers, json={
        "target_entity_id": target["id"], "preview_token": preview.json()["preview_token"],
        "confirm_merge": True, "notes": "Confirmed synonyms",
    })
    assert merge.status_code == 201
    return (UUID(org["organization"]["id"]), UUID(ko["id"]), UUID(target["id"]),
            UUID(source["id"]), UUID(merge.json()["id"]), UUID(org["user"]["id"]))


def test_record_merge_inheritance_filters_invalid_and_duplicate_labels(db_session, merged_entities):
    organization_id, knowledge_object_id, target_entity_id, source_entity_id, merge_event_id, actor_user_id = merged_entities

    labels = [
        "  Alpha  ",
        "",
        "   ",
        None,
        123,
        "alpha",
        "ALPHA",
        "Beta",
        "beta",
        "Gamma",
    ]

    events = record_merge_inheritance(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        target_entity_id=target_entity_id,
        source_entity_id=source_entity_id,
        labels=labels,
        merge_event_id=merge_event_id,
        actor_user_id=actor_user_id,
    )

    assert [event.alias_label for event in events] == ["  Alpha  ", "Beta", "Gamma"]
    assert [event.normalized_key for event in events] == ["alpha", "beta", "gamma"]
    assert all(event.organization_id == organization_id for event in events)
    assert all(event.knowledge_object_id == knowledge_object_id for event in events)
    assert all(event.entity_id == target_entity_id for event in events)
    assert all(event.event_type == "inherited" for event in events)
    assert all(event.origin == "entity_merge" for event in events)
    assert all(event.source_entity_id == source_entity_id for event in events)
    assert all(event.merge_event_id == merge_event_id for event in events)
    assert all(event.actor_user_id == actor_user_id for event in events)
    assert not db_session.new

    persisted = db_session.scalars(
        select(EntityAliasEvent)
        .where(EntityAliasEvent.entity_id == target_entity_id,
               EntityAliasEvent.id.in_([event.id for event in events]))
        .order_by(EntityAliasEvent.normalized_key)
    ).all()
    assert [event.normalized_key for event in persisted] == ["alpha", "beta", "gamma"]
    assert [event.alias_label for event in persisted] == ["  Alpha  ", "Beta", "Gamma"]


def test_record_merge_inheritance_returns_empty_without_persisting_when_no_valid_labels(db_session, merged_entities):
    organization_id, knowledge_object_id, target_entity_id, source_entity_id, merge_event_id, actor_user_id = merged_entities

    existing = set(db_session.scalars(select(EntityAliasEvent.id)))
    events = record_merge_inheritance(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        target_entity_id=target_entity_id,
        source_entity_id=source_entity_id,
        labels=["", "   ", None, 7, {"alias": "ignored"}],
        merge_event_id=merge_event_id,
        actor_user_id=actor_user_id,
    )

    assert events == []
    assert not db_session.new
    assert set(db_session.scalars(select(EntityAliasEvent.id))) == existing
