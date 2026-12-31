"""
Knowledge Object service.

Centerpiece of this module: every meaningful update to a KnowledgeObject
writes an immutable KnowledgeVersion snapshot first (master spec section
21: "diff, audit, rollback, review, publishing status"). This is not
optional/best-effort — `update_knowledge_object` and `publish` both go
through `_snapshot_and_bump_version`, so there is no code path that
mutates a KnowledgeObject without leaving a version behind.
"""

from datetime import datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.schemas.common import SortDirection, SortParams, apply_sort

from app.models.enums import KnowledgeObjectStatus
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_version import KnowledgeVersion
from app.models.knowledge_object_share import KnowledgeObjectShare
from app.models.source import Source
from app.models.user import User
from app.models.enums import UserStatus
from app.services.audit import record_audit_log
from app.services.slugs import slugify


class SlugConflictError(Exception):
    pass


def _serialize_snapshot(obj: KnowledgeObject) -> dict:
    return {
        "snapshot_schema": 2,
        "canonical_name": obj.canonical_name,
        "slug": obj.slug,
        "object_type": obj.object_type,
        "category_id": str(obj.category_id) if obj.category_id is not None else None,
        "description": obj.description,
        "status": obj.status.value,
        "language": obj.language,
        "confidence": float(obj.confidence) if obj.confidence is not None else None,
        "public_visibility": obj.public_visibility,
        "ai_visibility": obj.ai_visibility,
        "version": obj.version,
    }


def _snapshot_and_bump_version(
    db: Session, *, obj: KnowledgeObject, change_summary: str | None, actor_user_id: UUID,
    created_at: datetime | None = None,
) -> None:
    obj.version += 1
    db.flush()
    version_values = {
        "organization_id": obj.organization_id,
        "knowledge_object_id": obj.id,
        "version": obj.version,
        "snapshot": _serialize_snapshot(obj),
        "change_summary": change_summary,
        "created_by": actor_user_id,
    }
    if created_at is not None:
        version_values["created_at"] = created_at
    version_row = KnowledgeVersion(**version_values)
    db.add(version_row)


def filtered_knowledge_objects(
    *,
    organization_id: UUID,
    user_id: UUID,
    search: str | None = None,
    object_type: str | None = None,
    status: KnowledgeObjectStatus | None = None,
) -> Select:
    """The tenant-scoped, filtered knowledge-object query. Shared by the list
    and the overview so the two cannot filter differently."""
    shared = select(KnowledgeObjectShare.id).select_from(KnowledgeObjectShare).join(
        User, User.id == KnowledgeObjectShare.owner_user_id,
    ).where(
        KnowledgeObjectShare.organization_id == organization_id,
        KnowledgeObjectShare.knowledge_object_id == KnowledgeObject.id,
        KnowledgeObjectShare.recipient_user_id == user_id,
        KnowledgeObjectShare.revoked_at.is_(None),
        KnowledgeObject.owner_user_id == KnowledgeObjectShare.owner_user_id,
        User.organization_id == organization_id,
        User.status == UserStatus.ACTIVE,
        User.deleted_at.is_(None),
    ).correlate(KnowledgeObject).exists()
    base = select(KnowledgeObject).where(
        KnowledgeObject.organization_id == organization_id,
        or_(KnowledgeObject.owner_user_id == user_id,
            KnowledgeObject.status == KnowledgeObjectStatus.PUBLISHED, shared),
    )
    if search:
        pattern = f"%{search}%"
        base = base.where(
            KnowledgeObject.canonical_name.ilike(pattern) | KnowledgeObject.description.ilike(pattern)
        )
    if object_type:
        base = base.where(KnowledgeObject.object_type == object_type)
    if status:
        base = base.where(KnowledgeObject.status == status)
    return base


def list_knowledge_objects(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    limit: int,
    offset: int,
    search: str | None = None,
    object_type: str | None = None,
    status: KnowledgeObjectStatus | None = None,
    sort: SortParams | None = None,
    source_id: UUID | None = None,
) -> tuple[list[KnowledgeObject], int]:
    base = filtered_knowledge_objects(
        organization_id=organization_id, user_id=user_id, search=search, object_type=object_type, status=status
    )
    if source_id:
        # Objects with a claim backed by evidence from this source (V5-source-detail-tab-knowledge).
        from app.models.claim import Claim
        from app.models.claim_evidence import ClaimEvidence
        from app.models.evidence import Evidence

        base = base.where(select(Claim.id).join(ClaimEvidence, ClaimEvidence.claim_id == Claim.id)
                          .join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
                          .join(Source, Source.id == Evidence.source_id)
                          .where(Claim.knowledge_object_id == KnowledgeObject.id, Evidence.source_id == source_id,
                                 Evidence.organization_id == organization_id,
                                 Source.organization_id == organization_id,
                                 Source.owner_user_id == user_id).exists())

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, KnowledgeObject, sort, "created_at", SortDirection.DESC).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return list(rows), total


def get_knowledge_object_or_404(
    db: Session, *, object_id: UUID, organization_id: UUID, user_id: UUID,
) -> KnowledgeObject:
    obj = db.execute(select(KnowledgeObject).where(
        KnowledgeObject.id == object_id, KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.owner_user_id == user_id,
    )).scalar_one_or_none()
    if obj is None:
        raise HTTPException(status_code=404, detail="Knowledge object not found")
    return obj


def get_readable_knowledge_object_or_404(
    db: Session, *, object_id: UUID, organization_id: UUID, user_id: UUID,
) -> KnowledgeObject:
    """Return an owned or organization-published knowledge object for read-only views."""
    shared = select(KnowledgeObjectShare.id).select_from(KnowledgeObjectShare).join(
        User, User.id == KnowledgeObjectShare.owner_user_id,
    ).where(
        KnowledgeObjectShare.organization_id == organization_id,
        KnowledgeObjectShare.knowledge_object_id == KnowledgeObject.id,
        KnowledgeObjectShare.recipient_user_id == user_id,
        KnowledgeObjectShare.revoked_at.is_(None),
        KnowledgeObject.owner_user_id == KnowledgeObjectShare.owner_user_id,
        User.organization_id == organization_id,
        User.status == UserStatus.ACTIVE,
        User.deleted_at.is_(None),
    ).correlate(KnowledgeObject).exists()
    obj = db.execute(select(KnowledgeObject).where(
        KnowledgeObject.id == object_id,
        KnowledgeObject.organization_id == organization_id,
        or_(KnowledgeObject.owner_user_id == user_id,
            KnowledgeObject.status == KnowledgeObjectStatus.PUBLISHED, shared),
    )).scalar_one_or_none()
    if obj is None:
        raise HTTPException(status_code=404, detail="Knowledge object not found")
    return obj


def create_knowledge_object(
    db: Session,
    *,
    organization_id: UUID,
    canonical_name: str,
    slug: str | None,
    object_type: str,
    description: str | None,
    language: str,
    confidence: float | None,
    actor_user_id: UUID,
    owner_user_id: UUID | None = None,
    commit: bool = True,
) -> KnowledgeObject:
    base_slug = slugify(slug or canonical_name)
    candidate = base_slug
    suffix = 1
    while db.execute(
        select(KnowledgeObject).where(
            KnowledgeObject.organization_id == organization_id, KnowledgeObject.slug == candidate
        )
    ).scalar_one_or_none():
        suffix += 1
        candidate = f"{base_slug}-{suffix}"

    obj = KnowledgeObject(
        organization_id=organization_id,
        owner_user_id=owner_user_id if owner_user_id is not None else actor_user_id,
        canonical_name=canonical_name,
        slug=candidate,
        object_type=object_type,
        description=description,
        status=KnowledgeObjectStatus.DRAFT,
        language=language,
        confidence=confidence,
    )
    db.add(obj)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise SlugConflictError(candidate) from exc

    # Version 1 is the creation snapshot itself.
    version_row = KnowledgeVersion(
        organization_id=obj.organization_id,
        knowledge_object_id=obj.id,
        version=obj.version,
        snapshot=_serialize_snapshot(obj),
        change_summary="Created",
        created_by=actor_user_id,
    )
    db.add(version_row)

    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="knowledge_object.created",
        resource_type="knowledge_object",
        resource_id=obj.id,
        new_value={"canonical_name": obj.canonical_name, "slug": obj.slug},
    )
    if commit:
        db.commit()
        db.refresh(obj)
    return obj


def update_knowledge_object(
    db: Session,
    *,
    obj: KnowledgeObject,
    canonical_name: str | None,
    description: str | None,
    status: KnowledgeObjectStatus | None,
    language: str | None,
    confidence: float | None,
    public_visibility: bool | None,
    ai_visibility: bool | None,
    change_summary: str | None,
    actor_user_id: UUID,
    category_id: UUID | None = None,
) -> KnowledgeObject:
    old_value = _serialize_snapshot(obj)

    if canonical_name is not None:
        obj.canonical_name = canonical_name
    if description is not None:
        obj.description = description
    if status is not None:
        obj.status = status
    if language is not None:
        obj.language = language
    if confidence is not None:
        obj.confidence = confidence
    if public_visibility is not None:
        obj.public_visibility = public_visibility
    if ai_visibility is not None:
        obj.ai_visibility = ai_visibility
    if category_id is not None:
        # ADR-114: the category must belong to this tenant, or the topic could inherit a foreign schema
        from app.models.knowledge_schema import Category

        cat = db.execute(
            select(Category).where(Category.id == category_id, Category.organization_id == obj.organization_id)
        ).scalar_one_or_none()
        if cat is None:
            raise HTTPException(status_code=404, detail="Category not found.")
        obj.category_id = category_id

    _snapshot_and_bump_version(
        db, obj=obj, change_summary=change_summary, actor_user_id=actor_user_id
    )

    record_audit_log(
        db,
        organization_id=obj.organization_id,
        user_id=actor_user_id,
        action="knowledge_object.updated",
        resource_type="knowledge_object",
        resource_id=obj.id,
        old_value=old_value,
        new_value=_serialize_snapshot(obj),
    )
    db.commit()
    db.refresh(obj)
    return obj


def publish_knowledge_object(db: Session, *, obj: KnowledgeObject, actor_user_id: UUID) -> KnowledgeObject:
    return update_knowledge_object(
        db,
        obj=obj,
        canonical_name=None,
        description=None,
        status=KnowledgeObjectStatus.PUBLISHED,
        language=None,
        confidence=None,
        public_visibility=True,
        ai_visibility=None,
        change_summary="Published",
        actor_user_id=actor_user_id,
    )


def archive_knowledge_object(db: Session, *, obj: KnowledgeObject, actor_user_id: UUID) -> KnowledgeObject:
    return update_knowledge_object(
        db,
        obj=obj,
        canonical_name=None,
        description=None,
        status=KnowledgeObjectStatus.ARCHIVED,
        language=None,
        confidence=None,
        public_visibility=False,
        ai_visibility=False,
        change_summary="Archived",
        actor_user_id=actor_user_id,
    )


def list_knowledge_versions(
    db: Session, *, knowledge_object_id: UUID, organization_id: UUID, user_id: UUID
) -> list[KnowledgeVersion]:
    get_knowledge_object_or_404(db, object_id=knowledge_object_id,
                                organization_id=organization_id, user_id=user_id)
    rows = (
        db.execute(
            select(KnowledgeVersion)
            .where(
                KnowledgeVersion.knowledge_object_id == knowledge_object_id,
                KnowledgeVersion.organization_id == organization_id,
            )
            .order_by(KnowledgeVersion.version.desc())
        )
        .scalars()
        .all()
    )
    return list(rows)
