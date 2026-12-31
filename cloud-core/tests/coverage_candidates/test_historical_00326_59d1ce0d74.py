"""Regression tests for entity merge redirect resolution."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.models.entity import Entity
from app.services.entity_service import resolve_entity_redirect


def _as_uuid(value) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _required_value(column, *, organization_id: UUID, canonical_name: str):
    name = column.name
    if name in {"canonical_name", "name", "display_name", "label", "title"}:
        return canonical_name
    if "normalized" in name or "slug" in name:
        return canonical_name.casefold().replace(" ", "-")
    if name.endswith("_id"):
        return organization_id

    enums = getattr(column.type, "enums", None)
    if enums:
        return enums[0]

    try:
        python_type = column.type.python_type
    except NotImplementedError:
        return "test"

    if python_type is str:
        return "test"
    if python_type is bool:
        return False
    if python_type is int:
        return 0
    if python_type is float:
        return 0.0
    if python_type is datetime:
        return datetime.now(timezone.utc)
    if python_type is UUID:
        return uuid4()
    if python_type is dict:
        return {}
    if python_type is list:
        return []
    return "test"


def _entity_kwargs(
    *,
    entity_id: UUID,
    organization_id: UUID,
    knowledge_object_id: UUID,
    canonical_name: str,
    merged_into_entity_id: UUID | None = None,
) -> dict:
    columns = {column.name: column for column in Entity.__table__.columns}
    candidates = {
        "id": entity_id,
        "organization_id": organization_id,
        "knowledge_object_id": knowledge_object_id,
        "canonical_name": canonical_name,
        "merged_into_entity_id": merged_into_entity_id,
    }
    values = {name: value for name, value in candidates.items() if name in columns}

    for name, column in columns.items():
        if name in values:
            continue
        if (
            column.primary_key
            or column.nullable
            or column.default is not None
            or column.server_default is not None
        ):
            continue
        values[name] = _required_value(
            column,
            organization_id=organization_id,
            canonical_name=canonical_name,
        )
    return values


def _create_knowledge_object(client, org: dict) -> UUID:
    response = client.post(
        "/api/v1/knowledge",
        json={
            "canonical_name": f"Knowledge {uuid4()}",
            "object_type": "plant",
        },
        headers=org["headers"],
    )
    assert response.status_code in (200, 201), response.text
    return _as_uuid(response.json()["id"])


def _create_entity(
    db_session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID,
    canonical_name: str,
    merged_into_entity_id: UUID | None = None,
) -> Entity:
    entity_id = uuid4()
    entity = Entity(
        **_entity_kwargs(
            entity_id=entity_id,
            organization_id=organization_id,
            knowledge_object_id=knowledge_object_id,
            canonical_name=canonical_name,
            merged_into_entity_id=merged_into_entity_id,
        )
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def test_resolve_entity_redirect_rejects_merge_cycle(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = _as_uuid(org["organization"]["id"])
    knowledge_object_id = _create_knowledge_object(client, org)

    first = _create_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name=f"First {uuid4()}",
    )
    second = _create_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name=f"Second {uuid4()}",
    )
    first_id = first.id
    second_id = second.id

    first.merged_into_entity_id = second_id
    second.merged_into_entity_id = first_id
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        resolve_entity_redirect(
            db_session,
            entity_id=first_id,
            organization_id=organization_id,
        )

    assert exc_info.value.status_code == 409
    assert "cycle" in exc_info.value.detail.lower()


def test_resolve_entity_redirect_missing_entity_returns_none(
    register_org, db_session
) -> None:
    org = register_org()
    organization_id = _as_uuid(org["organization"]["id"])

    assert (
        resolve_entity_redirect(
            db_session,
            entity_id=uuid4(),
            organization_id=organization_id,
        )
        is None
    )


def test_resolve_entity_redirect_other_tenant_entity_returns_none(
    client, register_org, db_session
) -> None:
    owner_org = register_org()
    other_org = register_org()
    owner_organization_id = _as_uuid(owner_org["organization"]["id"])
    other_organization_id = _as_uuid(other_org["organization"]["id"])
    knowledge_object_id = _create_knowledge_object(client, owner_org)

    entity = _create_entity(
        db_session,
        organization_id=owner_organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name=f"Tenant Entity {uuid4()}",
    )

    assert (
        resolve_entity_redirect(
            db_session,
            entity_id=entity.id,
            organization_id=other_organization_id,
        )
        is None
    )


def test_resolve_entity_redirect_returns_terminal_entity(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = _as_uuid(org["organization"]["id"])
    knowledge_object_id = _create_knowledge_object(client, org)

    entity = _create_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name=f"Terminal Entity {uuid4()}",
    )

    assert (
        resolve_entity_redirect(
            db_session,
            entity_id=entity.id,
            organization_id=organization_id,
        )
        == entity.id
    )
