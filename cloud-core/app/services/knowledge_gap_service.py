"""KnowledgeGap service."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.schemas.common import SortDirection, SortParams, apply_sort

from app.models.conversation import ConversationResearchRequest
from app.models.enums import GapPriority, GapRecommendedAction, GapStatus, GapType
from app.models.knowledge_gap import KnowledgeGap
from app.security.chat_ownership import readable_knowledge_gap_clause
from app.security.tenant import get_tenant_scoped_or_404
from app.services.audit import record_audit_log
from app.services.knowledge_service import get_knowledge_object_or_404


def list_knowledge_gaps(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    knowledge_object_id: UUID | None,
    status: GapStatus | None,
    sort: SortParams | None = None,
    limit: int,
    offset: int,
) -> tuple[list[KnowledgeGap], int]:
    base = select(KnowledgeGap).where(KnowledgeGap.organization_id == organization_id)
    base = base.where(readable_knowledge_gap_clause(user_id))
    if knowledge_object_id:
        base = base.where(KnowledgeGap.knowledge_object_id == knowledge_object_id)
    if status:
        base = base.where(KnowledgeGap.status == status)

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(
            apply_sort(base, KnowledgeGap, sort, "created_at", SortDirection.DESC)
            .options(joinedload(KnowledgeGap.knowledge_object))  # the name, in the same query
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return list(rows), total


def get_knowledge_gap_or_404(db: Session, *, gap_id: UUID, organization_id: UUID, user_id: UUID) -> KnowledgeGap:
    gap = db.execute(select(KnowledgeGap).where(
        KnowledgeGap.id == gap_id, KnowledgeGap.organization_id == organization_id,
        readable_knowledge_gap_clause(user_id),
    )).scalar_one_or_none()
    if gap is None:
        raise HTTPException(status_code=404, detail="Knowledge gap not found")
    return gap


def _gap_is_chat_linked(db: Session, *, organization_id: UUID, gap_id: UUID) -> bool:
    return db.scalar(select(ConversationResearchRequest.id).where(
        ConversationResearchRequest.organization_id == organization_id,
        ConversationResearchRequest.knowledge_gap_id == gap_id,
    ).limit(1)) is not None


def create_knowledge_gap(
    db: Session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID,
    gap_type: GapType,
    description: str,
    priority: GapPriority,
    recommended_action: GapRecommendedAction | None,
    actor_user_id: UUID,
    commit: bool = True,
    owner_user_id: UUID | None = None,
) -> KnowledgeGap:
    if owner_user_id is None:
        # Shared gaps require ownership of the canonical knowledge.
        get_knowledge_object_or_404(
            db,
            object_id=knowledge_object_id,
            organization_id=organization_id,
            user_id=actor_user_id,
        )
    else:
        # Private gaps never grant canonical knowledge write access.
        if owner_user_id != actor_user_id:
            raise HTTPException(404, "Knowledge object not found")

        # Reuse the chat authorization contract, not published visibility.
        from app.services import chat_service

        settings = chat_service.get_settings(db, organization_id)
        if settings is None or not settings.enabled:
            raise HTTPException(404, "Knowledge object not found")

        if knowledge_object_id not in chat_service.allowed_topic_ids(
            db, settings, organization_id, actor_user_id
        ):
            raise HTTPException(404, "Knowledge object not found")

    gap = KnowledgeGap(
        organization_id=organization_id,
        privacy_state="private" if owner_user_id is not None else "shared",
        owner_user_id=owner_user_id,
        knowledge_object_id=knowledge_object_id,
        gap_type=gap_type,
        description=description,
        priority=priority,
        status=GapStatus.OPEN,
        recommended_action=recommended_action,
    )
    db.add(gap)
    db.flush()

    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="knowledge_gap.created",
        resource_type="knowledge_gap",
        resource_id=gap.id,
        new_value={"gap_type": gap.gap_type.value, "priority": gap.priority.value},
    )
    if owner_user_id is None:
        from app.services import knowledge_graph_version_service as graph_versions

        graph_versions.record_graph_revision(
            db, organization_id=organization_id, knowledge_object_ids={knowledge_object_id},
            actor_user_id=actor_user_id, change_summary="Knowledge gap created",
            changes=[graph_versions.change("knowledge_gap", gap.id, None, graph_versions.snapshot_gap(gap))],
        )
    if commit:
        db.commit()
        db.refresh(gap)
    return gap


def update_knowledge_gap(
    db: Session,
    *,
    gap: KnowledgeGap,
    description: str | None,
    priority: GapPriority | None,
    status: GapStatus | None,
    recommended_action: GapRecommendedAction | None,
    actor_user_id: UUID,
    commit: bool = True,
) -> KnowledgeGap:
    if gap.source_evidence_conflict_id is not None and (
        (status is not None and status != gap.status)
        or (recommended_action is not None and recommended_action != gap.recommended_action)
    ):
        raise HTTPException(
            status_code=409,
            detail="The status and recommended action of a conflict-linked gap follow its Evidence Conflict review state.",
        )

    from app.services import knowledge_graph_version_service as graph_versions

    records_canonical_history = gap.privacy_state == "shared" and not _gap_is_chat_linked(
        db, organization_id=gap.organization_id, gap_id=gap.id,
    )
    before = graph_versions.snapshot_gap(gap) if records_canonical_history else None
    old_value = {"status": gap.status.value, "priority": gap.priority.value}

    if description is not None:
        gap.description = description
    if priority is not None:
        gap.priority = priority
    if status is not None:
        gap.status = status
    if recommended_action is not None:
        gap.recommended_action = recommended_action

    db.flush()
    record_audit_log(
        db,
        organization_id=gap.organization_id,
        user_id=actor_user_id,
        action="knowledge_gap.updated",
        resource_type="knowledge_gap",
        resource_id=gap.id,
        old_value=old_value,
        new_value={"status": gap.status.value, "priority": gap.priority.value},
    )
    if records_canonical_history:
        graph_versions.record_graph_revision(
            db, organization_id=gap.organization_id, knowledge_object_ids={gap.knowledge_object_id},
            actor_user_id=actor_user_id, change_summary="Knowledge gap updated",
            changes=[graph_versions.change("knowledge_gap", gap.id, before, graph_versions.snapshot_gap(gap))],
        )
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(gap)
    return gap
