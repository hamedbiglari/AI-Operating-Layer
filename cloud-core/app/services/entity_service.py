"""
Entity service. Every entity is created under an explicit, tenant-owned
Knowledge Object — `knowledge_service.get_knowledge_object_or_404` is
used to verify that before an Entity row is ever written, so an entity
can never be attached to another organization's Knowledge Object.
"""

import unicodedata
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.schemas.common import SortDirection, SortParams, apply_sort

from app.models.entity import Entity
from app.models.knowledge_object import KnowledgeObject
from app.security.tenant import get_tenant_scoped_or_404
from app.services.audit import record_audit_log
from app.services.knowledge_service import get_knowledge_object_or_404
from app.services import entity_alias_service, knowledge_graph_version_service


def _clean_name(value: str) -> str:
    cleaned = " ".join(unicodedata.normalize("NFC", value).split())
    if not cleaned:
        raise HTTPException(status_code=422, detail="Entity names cannot be blank")
    return cleaned


def _name_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _clean_aliases(canonical_name: str, aliases: list[str] | None) -> list[str] | None:
    if aliases is None:
        return None
    seen = {_name_key(canonical_name)}
    cleaned: list[str] = []
    for alias in aliases:
        if not isinstance(alias, str):
            continue
        value = " ".join(unicodedata.normalize("NFC", alias).split())
        key = _name_key(value)
        if not key or key in seen:
            continue
        seen.add(key)
        cleaned.append(value)
    return cleaned


def list_entities(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    knowledge_object_id: UUID | None,
    sort: SortParams | None = None,
    limit: int,
    offset: int,
) -> tuple[list[Entity], int]:
    base = select(Entity).join(KnowledgeObject, KnowledgeObject.id == Entity.knowledge_object_id).where(
        Entity.organization_id == organization_id, KnowledgeObject.owner_user_id == user_id,
        Entity.merged_into_entity_id.is_(None),
    )
    if knowledge_object_id:
        base = base.where(Entity.knowledge_object_id == knowledge_object_id)

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, Entity, sort, "created_at", SortDirection.DESC).limit(limit).offset(offset)).scalars().all()
    )
    return list(rows), total


def get_entity_or_404(db: Session, *, entity_id: UUID, organization_id: UUID, user_id: UUID) -> Entity:
    entity = db.execute(select(Entity).join(KnowledgeObject, KnowledgeObject.id == Entity.knowledge_object_id).where(
        Entity.id == entity_id, Entity.organization_id == organization_id,
        KnowledgeObject.organization_id == organization_id, KnowledgeObject.owner_user_id == user_id,
    )).scalar_one_or_none()
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    if entity.merged_into_entity_id is not None:
        target_id = resolve_entity_redirect(
            db, entity_id=entity.merged_into_entity_id, organization_id=organization_id,
        )
        raise HTTPException(
            status_code=409,
            detail={
                "code": "entity_merged",
                "message": "Entity was merged",
                "merged_into_entity_id": str(target_id or entity.merged_into_entity_id),
            },
        )
    return entity


def resolve_entity_redirect(db: Session, *, entity_id: UUID | None, organization_id: UUID) -> UUID | None:
    """Resolve an immutable graph reference to its current tenant-owned Entity."""
    if entity_id is None:
        return None
    visited: set[UUID] = set()
    current_id = entity_id
    while True:
        if current_id in visited:
            raise HTTPException(status_code=409, detail="Entity merge redirect cycle detected")
        visited.add(current_id)
        row = db.execute(select(Entity.id, Entity.merged_into_entity_id).where(
            Entity.id == current_id, Entity.organization_id == organization_id,
        )).one_or_none()
        if row is None:
            return None
        if row.merged_into_entity_id is None:
            return row.id
        current_id = row.merged_into_entity_id


def create_entity(
    db: Session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID,
    entity_type: str,
    canonical_name: str,
    aliases: list[str] | None,
    external_ids: dict[str, str] | None,
    language: str,
    actor_user_id: UUID,
    commit: bool = True,
) -> Entity:
    # Raises 404 if the knowledge object doesn't exist or belongs to
    # another organization — this IS the tenant-isolation check for
    # entity creation, not a separate step.
    get_knowledge_object_or_404(db, object_id=knowledge_object_id, organization_id=organization_id,
                                user_id=actor_user_id)
    canonical_name = _clean_name(canonical_name)
    aliases = _clean_aliases(canonical_name, aliases)

    entity = Entity(
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        entity_type=entity_type,
        canonical_name=canonical_name,
        aliases=aliases,
        external_ids=external_ids,
        language=language,
    )
    db.add(entity)
    db.flush()
    alias_events = entity_alias_service.record_editor_changes(
        db, entity=entity, old_aliases=[], new_aliases=entity.aliases, actor_user_id=actor_user_id,
    )

    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="entity.created",
        resource_type="entity",
        resource_id=entity.id,
        new_value={"canonical_name": entity.canonical_name, "entity_type": entity.entity_type,
                   "aliases": entity.aliases},
    )
    graph_changes = [knowledge_graph_version_service.change(
        "entity", entity.id, None, knowledge_graph_version_service.snapshot_entity(entity),
    )]
    graph_changes.extend(knowledge_graph_version_service.change(
        "entity_alias_event", event.id, None,
        {"entity_id": str(event.entity_id), "alias_label": event.alias_label,
         "event_type": event.event_type, "origin": event.origin},
    ) for event in alias_events)
    knowledge_graph_version_service.record_graph_revision(
        db, organization_id=organization_id, knowledge_object_ids={knowledge_object_id},
        actor_user_id=actor_user_id, change_summary="Entity created", changes=graph_changes,
    )
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(entity)
    return entity


def update_entity(
    db: Session,
    *,
    entity: Entity,
    entity_type: str | None,
    canonical_name: str | None,
    aliases: list[str] | None,
    external_ids: dict[str, str] | None,
    language: str | None,
    actor_user_id: UUID,
) -> Entity:
    if entity.merged_into_entity_id is not None:
        raise HTTPException(status_code=409, detail="Merged Entities cannot be edited")
    graph_before = knowledge_graph_version_service.snapshot_entity(entity)
    old_aliases = list(entity.aliases or [])
    old_value = {"canonical_name": entity.canonical_name, "entity_type": entity.entity_type,
                 "aliases": entity.aliases}

    if entity_type is not None:
        entity.entity_type = entity_type
    if canonical_name is not None:
        entity.canonical_name = _clean_name(canonical_name)
    if aliases is not None:
        entity.aliases = aliases
    entity.canonical_name = _clean_name(entity.canonical_name)
    entity.aliases = _clean_aliases(entity.canonical_name, entity.aliases)
    if external_ids is not None:
        entity.external_ids = external_ids
    if language is not None:
        entity.language = language

    db.flush()
    alias_events = entity_alias_service.record_editor_changes(
        db, entity=entity, old_aliases=old_aliases, new_aliases=entity.aliases, actor_user_id=actor_user_id,
    )
    record_audit_log(
        db,
        organization_id=entity.organization_id,
        user_id=actor_user_id,
        action="entity.updated",
        resource_type="entity",
        resource_id=entity.id,
        old_value=old_value,
        new_value={"canonical_name": entity.canonical_name, "entity_type": entity.entity_type,
                   "aliases": entity.aliases},
    )
    graph_changes = [knowledge_graph_version_service.change(
        "entity", entity.id, graph_before, knowledge_graph_version_service.snapshot_entity(entity),
    )]
    graph_changes.extend(knowledge_graph_version_service.change(
        "entity_alias_event", event.id, None,
        {"entity_id": str(event.entity_id), "alias_label": event.alias_label,
         "event_type": event.event_type, "origin": event.origin},
    ) for event in alias_events)
    knowledge_graph_version_service.record_graph_revision(
        db, organization_id=entity.organization_id, knowledge_object_ids={entity.knowledge_object_id},
        actor_user_id=actor_user_id, change_summary="Entity updated", changes=graph_changes,
    )
    db.commit()
    db.refresh(entity)
    return entity
