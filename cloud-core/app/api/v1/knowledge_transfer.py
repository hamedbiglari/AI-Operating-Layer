"""Knowledge Transfer Packages API (prompt v5 §21, §51-53; ADR-134).

A person (or an integration acting for one) may submit a package directly; worker packages arrive through AI
jobs with `output_contract='ktp_v1'`. Either way the same validator and reconciler decide what is accepted, and
every package is listed with its per-claim verdicts so nothing that was rejected disappears silently.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.enums import KNOWLEDGE_EDITOR_ROLES
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_component_audit import KnowledgeComponentAudit
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.user import User
from app.schemas.common import Page, PaginationParams, SortDirection, SortParams, apply_sort
from app.schemas.entity_resolution import (
    ApplyEntityResolutionsIn,
    EntityResolutionDecisionCreate,
    EntityResolutionDecisionRead,
    EntityResolutionNewEntityCreate,
    EntityResolutionReviewEventRead,
)
from app.security.dependencies import get_current_user, is_platform_admin, require_roles
from app.services import entity_resolution_service, knowledge_reconciliation_service as svc
from app.services import ai_job_service, knowledge_transfer_job_service
from app.services import knowledge_component_audit_service

router = APIRouter(prefix="/knowledge-transfer", tags=["knowledge-transfer"])


def _visible_packages_query(db: Session, user: User):
    query = select(KnowledgeTransferRecord).join(
        KnowledgeObject,
        (KnowledgeObject.id == KnowledgeTransferRecord.knowledge_object_id)
        & (KnowledgeObject.organization_id == KnowledgeTransferRecord.organization_id),
    ).where(KnowledgeTransferRecord.organization_id == user.organization_id)
    if not is_platform_admin(db, user.id):
        query = query.where(KnowledgeObject.owner_user_id == user.id)
    return query


def _require_package_access(db: Session, *, package_id: UUID, user: User) -> KnowledgeTransferRecord:
    package = db.execute(
        _visible_packages_query(db, user).where(KnowledgeTransferRecord.id == package_id)
    ).scalar_one_or_none()
    if package is None:
        raise HTTPException(status_code=404, detail="Package not found")
    return package


def _require_editor_access(user: User) -> None:
    if user.role not in KNOWLEDGE_EDITOR_ROLES:
        raise HTTPException(status_code=403, detail="A knowledge editor role is required")


class PackageIn(BaseModel):
    knowledge_object_id: UUID
    # The package as an object, or the exact text a worker returned.
    package: dict[str, Any] | str


class DocumentClaimExtractionIn(BaseModel):
    knowledge_object_id: UUID
    policy_id: UUID
    max_output_tokens: int = Field(default=900, ge=200, le=4000)


class PackageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID; knowledge_object_id: UUID; submitted_by: str; execution_id: UUID | None; job_key: str | None
    item_key: str | None; ktp_version: int | None; status: str; invalid_reason: str | None
    validation: dict; reconciliation: dict; reprocessed_from_id: UUID | None; created_at: datetime


class ComponentAuditReviewIn(BaseModel):
    disposition: Literal["represented", "duplicate", "contradictory", "irrelevant"]
    reason: str = Field(min_length=1, max_length=2000)
    claim_ids: list[UUID] = Field(default_factory=list, max_length=100)
    evidence_ids: list[UUID] = Field(default_factory=list, max_length=100)


class ComponentAuditRetryIn(BaseModel):
    policy_id: UUID


class ComponentAuditSemanticReviewIn(BaseModel):
    policy_id: UUID


class PackageDetail(PackageOut):
    raw: str = Field(description="The package exactly as received")


@router.post("/packages", response_model=PackageOut, status_code=201)
def submit(body: PackageIn, user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)), db: Session = Depends(get_db)):
    raw = body.package if isinstance(body.package, str) else json.dumps(body.package, ensure_ascii=False, sort_keys=True)
    rec = svc.ingest(db, organization_id=user.organization_id, knowledge_object_id=body.knowledge_object_id, raw=raw,
                     submitted_by=f"user:{user.id}", actor_user_id=user.id)
    return PackageOut.model_validate(rec)


@router.get("/packages/{package_id}/completeness-audit")
def read_completeness_audit(
    package_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    package = _require_package_access(db, package_id=package_id, user=user)
    from fastapi.encoders import jsonable_encoder

    result = knowledge_component_audit_service.package_summary(
        db, organization_id=user.organization_id, package_id=package.id,
    )
    return jsonable_encoder(result)


@router.post("/packages/{package_id}/completeness-audit/{audit_id}/review")
def review_completeness_component(
    package_id: UUID,
    audit_id: UUID,
    body: ComponentAuditReviewIn,
    user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    from fastapi.encoders import jsonable_encoder

    package = _require_package_access(db, package_id=package_id, user=user)
    item = db.execute(select(KnowledgeComponentAudit).where(
        KnowledgeComponentAudit.id == audit_id,
        KnowledgeComponentAudit.organization_id == user.organization_id,
        KnowledgeComponentAudit.package_id == package.id,
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Completeness audit component not found")
    reviewed = knowledge_component_audit_service.review_component(
        db, organization_id=user.organization_id, user_id=user.id, audit_id=audit_id,
        disposition=body.disposition, reason=body.reason,
        claim_ids=body.claim_ids, evidence_ids=body.evidence_ids,
    )
    return jsonable_encoder({"item": reviewed, "audit": knowledge_component_audit_service.package_summary(
        db, organization_id=user.organization_id, package_id=package.id,
    )})


@router.post("/packages/{package_id}/completeness-audit/{audit_id}/reprocess", status_code=202)
def reprocess_completeness_component(
    package_id: UUID,
    audit_id: UUID,
    body: ComponentAuditRetryIn,
    user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    package = _require_package_access(db, package_id=package_id, user=user)
    item = db.execute(select(KnowledgeComponentAudit).where(
        KnowledgeComponentAudit.id == audit_id,
        KnowledgeComponentAudit.organization_id == user.organization_id,
        KnowledgeComponentAudit.package_id == package.id,
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Completeness audit component not found")
    job, created = knowledge_component_audit_service.requeue_component(
        db, organization_id=user.organization_id, user_id=user.id,
        audit_id=audit_id, policy_id=body.policy_id,
    )
    return {"job_key": job.job_key, "status": job.status, "created": created,
            "attempt": item.attempt + 1, "max_attempts": 3,
            "coverage_complete": False}


@router.post("/packages/{package_id}/completeness-audit/{audit_id}/semantic-review", status_code=202)
def request_component_semantic_review(
    package_id: UUID,
    audit_id: UUID,
    body: ComponentAuditSemanticReviewIn,
    background: BackgroundTasks,
    user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    package = _require_package_access(db, package_id=package_id, user=user)
    item = db.execute(select(KnowledgeComponentAudit).where(
        KnowledgeComponentAudit.id == audit_id,
        KnowledgeComponentAudit.organization_id == user.organization_id,
        KnowledgeComponentAudit.package_id == package.id,
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Completeness audit component not found")
    job, created = knowledge_component_audit_service.request_semantic_review(
        db, organization_id=user.organization_id, user_id=user.id,
        audit_id=audit_id, policy_id=body.policy_id,
    )
    # Dispatching a queued idempotent job is safe if a prior HTTP response was
    # lost before its background task was submitted; the worker lease prevents
    # concurrent providers from processing the same job.
    if job.status == "queued":
        from app.api.v1.ai_center import _run_in_background
        background.add_task(_run_in_background, job.id)
    return {
        "job_id": str(job.id), "job_key": job.job_key, "status": job.status,
        "created": created, "semantic_review": (item.processing_outcome or {}).get("semantic_review", "queued"),
        "coverage_complete": False,
    }


@router.post("/documents/{document_id}/extract-claims", status_code=202)
def extract_document_claims(document_id: UUID, body: DocumentClaimExtractionIn, background: BackgroundTasks,
                            user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
                            db: Session = Depends(get_db)) -> dict:
    """Explicitly queue a source-grounded extraction job; document upload never triggers it."""
    job, created, item_count = knowledge_transfer_job_service.create_document_extraction_job(
        db,
        organization_id=user.organization_id,
        user_id=user.id,
        document_id=document_id,
        knowledge_object_id=body.knowledge_object_id,
        policy_id=body.policy_id,
        max_output_tokens=body.max_output_tokens,
    )
    if created:
        # Reuse the same Celery dispatch as AI Center jobs so budget/routing/leases remain centralized.
        from app.api.v1.ai_center import _run_in_background
        background.add_task(_run_in_background, job.id)
    return {
        "created": created,
        "job_id": str(job.id),
        "job_key": job.job_key,
        "status": job.status,
        "output_contract": job.output_contract,
        "item_count": item_count,
        "max_output_tokens": job.max_output_tokens,
        "counts": ai_job_service._counts(db, job),
    }


@router.get("/packages", response_model=Page[PackageOut])
def list_packages(knowledge_object_id: UUID | None = None, status: str | None = None,
                  p: PaginationParams = Depends(), sort: SortParams = Depends(),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = _visible_packages_query(db, user)
    if knowledge_object_id:
        q = q.where(KnowledgeTransferRecord.knowledge_object_id == knowledge_object_id)
    if status:
        q = q.where(KnowledgeTransferRecord.status == status)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, KnowledgeTransferRecord, sort, default_field="created_at",
                                 default_dir=SortDirection.DESC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[PackageOut](items=[PackageOut.model_validate(r) for r in rows], total=total, limit=p.limit,
                            offset=p.offset)


@router.get("/packages/{package_id}", response_model=PackageDetail)
def get_package(package_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rec = _require_package_access(db, package_id=package_id, user=user)
    return PackageDetail.model_validate(rec)


@router.get("/packages/{package_id}/entity-resolution-decisions", response_model=Page[EntityResolutionDecisionRead])
def list_entity_resolution_decisions(
    package_id: UUID,
    pagination: PaginationParams = Depends(),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_package_access(db, package_id=package_id, user=user)
    items, total = entity_resolution_service.list_entity_resolution_decisions(
        db,
        package_id=package_id,
        organization_id=user.organization_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=[EntityResolutionDecisionRead.model_validate(item) for item in items], total=total,
                limit=pagination.limit, offset=pagination.offset)


@router.get("/packages/{package_id}/entity-resolution-candidates")
def list_unmatched_entity_candidates(
    package_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_package_access(db, package_id=package_id, user=user)
    return {
        "items": entity_resolution_service.list_unmatched_entity_candidates(
            db, package_id=package_id, organization_id=user.organization_id,
        )
    }


@router.post(
    "/packages/{package_id}/entity-resolution-new-entities",
    status_code=201,
)
def create_entity_from_unmatched_candidate(
    package_id: UUID,
    payload: EntityResolutionNewEntityCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    from fastapi.encoders import jsonable_encoder

    _require_editor_access(user)
    _require_package_access(db, package_id=package_id, user=user)
    entity, decision, event, record = entity_resolution_service.create_entity_from_unmatched_candidate(
        db,
        package_id=package_id,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        payload=payload,
    )
    return jsonable_encoder({
        "entity": {
            "id": entity.id,
            "canonical_name": entity.canonical_name,
            "entity_type": entity.entity_type,
            "language": entity.language,
        },
        "decision": EntityResolutionDecisionRead.model_validate(decision).model_dump(mode="json"),
        "review_event": EntityResolutionReviewEventRead.model_validate(event).model_dump(mode="json"),
        "package": PackageOut.model_validate(record).model_dump(mode="json"),
    })


@router.get("/packages/{package_id}/entity-resolution-reviews", response_model=Page[EntityResolutionReviewEventRead])
def list_entity_resolution_review_events(
    package_id: UUID,
    pagination: PaginationParams = Depends(),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_package_access(db, package_id=package_id, user=user)
    items, total = entity_resolution_service.list_entity_resolution_review_events(
        db,
        package_id=package_id,
        organization_id=user.organization_id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=[EntityResolutionReviewEventRead.model_validate(item) for item in items], total=total,
                limit=pagination.limit, offset=pagination.offset)


@router.post(
    "/packages/{package_id}/entity-resolution-decisions",
    response_model=EntityResolutionReviewEventRead,
    status_code=201,
)
def review_entity_resolution_suggestion(
    package_id: UUID,
    payload: EntityResolutionDecisionCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_editor_access(user)
    _require_package_access(db, package_id=package_id, user=user)
    event = entity_resolution_service.review_entity_resolution_suggestion(
        db,
        package_id=package_id,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        payload=payload,
    )
    return EntityResolutionReviewEventRead.model_validate(event)


@router.post(
    "/packages/{package_id}/apply-confirmed-entity-resolutions",
    response_model=PackageOut,
    status_code=201,
)
def apply_confirmed_entity_resolutions(
    package_id: UUID,
    payload: ApplyEntityResolutionsIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_editor_access(user)
    _require_package_access(db, package_id=package_id, user=user)
    record = entity_resolution_service.apply_confirmed_entity_resolutions(
        db,
        package_id=package_id,
        organization_id=user.organization_id,
        actor_user_id=user.id,
        decision_ids=payload.decision_ids,
    )
    return PackageOut.model_validate(record)
