import base64
import json
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from app.models.entity import Entity
from app.services.entity_service import update_entity


def _actor_user_id(org: dict) -> UUID:
    token = org["headers"]["Authorization"].split()[1]
    payload = token.split(".")[1]
    padded = payload + "=" * (-len(payload) % 4)
    claims = json.loads(base64.urlsafe_b64decode(padded))
    return UUID(claims["sub"])


def _knowledge_object_id(client, org: dict, name: str) -> UUID:
    response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": name, "object_type": "plant"},
        headers=org["headers"],
    )
    assert response.status_code in (200, 201), response.text
    return UUID(response.json()["id"])


def _make_entity(
    db_session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID,
    canonical_name: str,
    entity_type: str = "plant",
    aliases: list[str] | None = None,
    external_ids: dict[str, str] | None = None,
    language: str = "en",
    merged_into_entity_id: UUID | None = None,
) -> Entity:
    entity = Entity(
        id=uuid4(),
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        entity_type=entity_type,
        canonical_name=canonical_name,
        aliases=list(aliases) if aliases is not None else [],
        external_ids=dict(external_ids) if external_ids is not None else {},
        language=language,
        merged_into_entity_id=merged_into_entity_id,
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def test_update_entity_rejects_merged_entity_without_mutating_it(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = UUID(org["organization"]["id"])
    knowledge_object_id = _knowledge_object_id(
        client, org, f"Merged guard {uuid4().hex}"
    )

    parent = _make_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name="Parent Entity",
    )
    merged = _make_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name="Merged Entity",
        external_ids={"source": "original"},
        language="en",
        merged_into_entity_id=parent.id,
    )

    with pytest.raises(HTTPException) as exc:
        update_entity(
            db_session,
            entity=merged,
            entity_type="organization",
            canonical_name="Should Not Apply",
            aliases=["Ignored"],
            external_ids={"source": "changed"},
            language="fa",
            actor_user_id=_actor_user_id(org),
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "Merged Entities cannot be edited"
    db_session.refresh(merged)
    assert merged.canonical_name == "Merged Entity"
    assert merged.entity_type == "plant"
    assert merged.aliases == []
    assert merged.external_ids == {"source": "original"}
    assert merged.language == "en"


def test_update_entity_applies_optional_fields_and_preserves_aliases_when_omitted(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = UUID(org["organization"]["id"])
    knowledge_object_id = _knowledge_object_id(
        client, org, f"Update fields {uuid4().hex}"
    )
    entity = _make_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name="Old Name",
        entity_type="plant",
        aliases=["Legacy Alias"],
        external_ids={"old": "value"},
        language="en",
    )

    updated = update_entity(
        db_session,
        entity=entity,
        entity_type="organization",
        canonical_name="  New   Canonical  ",
        aliases=None,
        external_ids={"wikidata": "Q42"},
        language="fa",
        actor_user_id=_actor_user_id(org),
    )

    assert updated.id == entity.id
    assert updated.entity_type == "organization"
    assert updated.canonical_name == "New Canonical"
    assert updated.aliases == ["Legacy Alias"]
    assert updated.external_ids == {"wikidata": "Q42"}
    assert updated.language == "fa"

    db_session.refresh(entity)
    assert entity.entity_type == "organization"
    assert entity.canonical_name == "New Canonical"
    assert entity.external_ids == {"wikidata": "Q42"}
    assert entity.language == "fa"


def test_update_entity_cleans_and_deduplicates_aliases_and_keeps_unspecified_fields(
    client, register_org, db_session
) -> None:
    org = register_org()
    organization_id = UUID(org["organization"]["id"])
    knowledge_object_id = _knowledge_object_id(
        client, org, f"Alias update {uuid4().hex}"
    )
    entity = _make_entity(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        canonical_name="Old Name",
        entity_type="plant",
        aliases=["Old Alias"],
        external_ids={"keep": "yes"},
        language="en",
    )

    updated = update_entity(
        db_session,
        entity=entity,
        entity_type=None,
        canonical_name="Canonical",
        aliases=["  Canonical  ", "  Alias   One ", "alias one", "Alias Two"],
        external_ids=None,
        language=None,
        actor_user_id=_actor_user_id(org),
    )

    assert updated.canonical_name == "Canonical"
    assert updated.entity_type == "plant"
    assert updated.aliases == ["Alias One", "Alias Two"]
    assert updated.external_ids == {"keep": "yes"}
    assert updated.language == "en"
