"""Regression tests for knowledge-schema sibling propagation (V2-TASK-00631)."""
import uuid

from sqlalchemy import select

from app.models.knowledge_schema import (
    Category,
    SectionDefinition,
    SectionPropagation,
)
from app.services.knowledge_schema_service import _propose_to_siblings

C = "/api/v1/categories"
K = "/api/v1/knowledge"


def _category(client, org):
    response = client.post(
        C,
        headers=org["headers"],
        json={
            "name": f"Medicinal plants {uuid.uuid4().hex[:8]}",
            "description": "Plants used medicinally",
            "starter": "medicinal_plant",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _topic(client, org, name, category_id):
    response = client.post(
        K,
        headers=org["headers"],
        json={"canonical_name": name, "object_type": "plant"},
    )
    assert response.status_code in (200, 201), response.text
    topic = response.json()
    assert topic.get("id"), topic

    patched = client.patch(
        f"{K}/{topic['id']}",
        headers=org["headers"],
        json={"category_id": category_id},
    )
    assert patched.status_code == 200, patched.text
    return patched.json()


def _first_definition(db_session, category_id):
    definition = db_session.execute(
        select(SectionDefinition)
        .where(SectionDefinition.category_id == category_id)
        .order_by(SectionDefinition.position)
    ).scalars().first()
    assert definition is not None
    return definition


def test_propose_to_siblings_skips_existing_source_and_adds_missing(
    client, register_org, db_session
):
    org = register_org()
    category_json = _category(client, org)
    source = _topic(client, org, "Source plant", category_json["id"])
    existing = _topic(client, org, "Existing plant", category_json["id"])
    missing = _topic(client, org, "Missing plant", category_json["id"])

    db_session.expire_all()
    category = db_session.get(Category, uuid.UUID(category_json["id"]))
    assert category is not None

    definition = _first_definition(db_session, category.id)
    definition.discovered_from_topic_id = uuid.UUID(source["id"])

    db_session.add(
        SectionPropagation(
            organization_id=category.organization_id,
            section_definition_id=definition.id,
            knowledge_object_id=uuid.UUID(existing["id"]),
            state="evaluated",
        )
    )
    db_session.flush()

    made = _propose_to_siblings(
        db_session,
        organization_id=category.organization_id,
        definition=definition,
    )
    assert made == 1
    db_session.flush()

    rows = db_session.execute(
        select(SectionPropagation).where(
            SectionPropagation.organization_id == category.organization_id,
            SectionPropagation.section_definition_id == definition.id,
        )
    ).scalars().all()
    by_topic = {row.knowledge_object_id: row for row in rows}

    assert set(by_topic) == {
        uuid.UUID(existing["id"]),
        uuid.UUID(missing["id"]),
    }
    assert by_topic[uuid.UUID(existing["id"])].state == "evaluated"
    assert by_topic[uuid.UUID(missing["id"])].state == "pending"
    assert uuid.UUID(source["id"]) not in by_topic

    assert _propose_to_siblings(
        db_session,
        organization_id=category.organization_id,
        definition=definition,
    ) == 0


def test_propose_to_siblings_creates_pending_for_all_siblings_when_absent(
    client, register_org, db_session
):
    org = register_org()
    category_json = _category(client, org)
    source = _topic(client, org, "Source plant", category_json["id"])
    first = _topic(client, org, "First sibling", category_json["id"])
    second = _topic(client, org, "Second sibling", category_json["id"])

    db_session.expire_all()
    category = db_session.get(Category, uuid.UUID(category_json["id"]))
    assert category is not None

    definition = _first_definition(db_session, category.id)
    definition.discovered_from_topic_id = uuid.UUID(source["id"])
    db_session.flush()

    made = _propose_to_siblings(
        db_session,
        organization_id=category.organization_id,
        definition=definition,
    )
    assert made == 2
    db_session.flush()

    rows = db_session.execute(
        select(SectionPropagation).where(
            SectionPropagation.organization_id == category.organization_id,
            SectionPropagation.section_definition_id == definition.id,
        )
    ).scalars().all()

    assert {row.knowledge_object_id for row in rows} == {
        uuid.UUID(first["id"]),
        uuid.UUID(second["id"]),
    }
    assert all(row.state == "pending" for row in rows)
    assert uuid.UUID(source["id"]) not in {row.knowledge_object_id for row in rows}
