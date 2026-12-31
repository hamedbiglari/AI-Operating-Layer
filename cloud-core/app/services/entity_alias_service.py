"""Write and read append-only provenance for Entity aliases."""

import unicodedata
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entity import Entity
from app.models.entity_alias_event import EntityAliasEvent


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def record_editor_changes(
    db: Session, *, entity: Entity, old_aliases: list[str] | None,
    new_aliases: list[str] | None, actor_user_id: UUID,
) -> list[EntityAliasEvent]:
    old = {_key(value): value for value in (old_aliases or []) if isinstance(value, str)}
    new = {_key(value): value for value in (new_aliases or []) if isinstance(value, str)}
    events = []
    for key in sorted(set(old) | set(new)):
        if key in old and old.get(key) == new.get(key):
            continue
        if key in old:
            events.append(EntityAliasEvent(
                organization_id=entity.organization_id, knowledge_object_id=entity.knowledge_object_id,
                entity_id=entity.id, alias_label=old[key], normalized_key=key,
                event_type="removed", origin="editor", actor_user_id=actor_user_id,
            ))
        if key in new:
            events.append(EntityAliasEvent(
                organization_id=entity.organization_id, knowledge_object_id=entity.knowledge_object_id,
                entity_id=entity.id, alias_label=new[key], normalized_key=key,
                event_type="added", origin="editor", actor_user_id=actor_user_id,
            ))
    db.add_all(events)
    if events:
        db.flush()
    return events


def record_merge_inheritance(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
    target_entity_id: UUID, source_entity_id: UUID, labels: list[str],
    merge_event_id: UUID, actor_user_id: UUID,
) -> list[EntityAliasEvent]:
    seen: set[str] = set()
    events = []
    for label in labels:
        if not isinstance(label, str) or not label.strip():
            continue
        key = _key(label)
        if key in seen:
            continue
        seen.add(key)
        events.append(EntityAliasEvent(
            organization_id=organization_id, knowledge_object_id=knowledge_object_id,
            entity_id=target_entity_id, alias_label=label, normalized_key=key,
            event_type="inherited", origin="entity_merge", source_entity_id=source_entity_id,
            merge_event_id=merge_event_id, actor_user_id=actor_user_id,
        ))
    db.add_all(events)
    if events:
        db.flush()
    return events


def list_alias_events(
    db: Session, *, entity_id: UUID, organization_id: UUID, limit: int, offset: int,
) -> tuple[int, list[EntityAliasEvent]]:
    entity_exists = db.scalar(select(Entity.id).where(
        Entity.id == entity_id, Entity.organization_id == organization_id,
    ))
    if entity_exists is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    base = select(EntityAliasEvent).where(
        EntityAliasEvent.entity_id == entity_id,
        EntityAliasEvent.organization_id == organization_id,
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(EntityAliasEvent.created_at.desc(), EntityAliasEvent.id.desc())
                      .limit(limit).offset(offset)).all()
    return total, list(rows)
