"""Source preparation and processing modes (master prompt section 7).

Mode A - Complete Resource Preparation (default): every selected source is
registered, classified, de-duplicated, validated, extracted, normalised,
provenance-preserved, integrity-verified, classified as retracted/eligible,
failure-checked and readiness-calculated before final scientific synthesis,
and the resulting versioned plan must be approved.

Mode B - Progressive Resource Processing: each source is analysed as soon as it
is ready (integrity checks complete before findings enter the evidence base),
intermediate evidence is persisted, the inventory is updated continuously,
completed sources are not re-analysed, and provisional synthesis is clearly
identified until remaining sources are reconciled.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.processing_plan import (
    ProcessingMode,
    ProcessingPlan,
    ProcessingPlanStatus,
    ProcessingTaskStatus,
)
from app.models.publication_integrity import PublicationIntegrityStatus as S, is_retracted
from app.models.source import Source
from app.services import processing_plan_service as plans
from app.services.audit import record_audit_log

# Section 7 Mode A steps, in order.
COMPLETE_PREPARATION_STAGES = (
    "register_sources",
    "classify_source_types",
    "detect_duplicates",
    "validate_accessibility",
    "extract_content",
    "normalize_content",
    "preserve_provenance",
    "verify_publication_integrity",
    "identify_retracted",
    "determine_evidence_eligibility",
    "identify_failures",
    "calculate_source_readiness",
    "generate_plan",
    "obtain_approvals",
)

# Section 7 Mode B per-source stages (run as soon as a source is ready).
PROGRESSIVE_SOURCE_STAGES = (
    "extract_content",
    "normalize_content",
    "preserve_provenance",
    "verify_publication_integrity",
    "determine_evidence_eligibility",
)

READINESS_READY = "ready"
READINESS_FAILED = "failed"
READINESS_EXCLUDED = "excluded"
READINESS_PENDING = "pending"

SAFE_MODE_SWITCH_STATUSES = frozenset({
    ProcessingPlanStatus.DRAFT.value,
    ProcessingPlanStatus.PAUSED.value,
})


def source_readiness_state(source: Source) -> str:
    """Classify one source for the processing inventory (section 7)."""
    status = source.publication_integrity_status
    if is_retracted(status):
        return READINESS_EXCLUDED
    if status in (S.VERIFICATION_FAILED.value, S.MANUAL_REVIEW_REQUIRED.value):
        return READINESS_FAILED
    if status == S.NOT_RETRACTED.value and source.scientific_evidence_eligible:
        return READINESS_READY
    return READINESS_PENDING


def source_readiness(db: Session, *, organization_id: UUID, source_ids: list) -> dict:
    """Account for every selected source as ready / failed / excluded / pending.

    Every selected source id lands in exactly one bucket (or ``missing`` when it
    does not exist in this tenant): a source can never disappear silently from
    the processing inventory. ``coverage_complete`` is False while any selected
    source is still pending or failed, so synthesis cannot claim full coverage.
    """
    ids = [UUID(str(s)) for s in source_ids]
    rows = db.execute(
        select(Source).where(Source.organization_id == organization_id, Source.id.in_(ids))
    ).scalars().all()
    by_id = {str(row.id): row for row in rows}
    buckets = {READINESS_READY: [], READINESS_FAILED: [], READINESS_EXCLUDED: [], READINESS_PENDING: []}
    missing: list[str] = []
    for sid in ids:
        row = by_id.get(str(sid))
        if row is None:
            missing.append(str(sid))
            continue
        buckets[source_readiness_state(row)].append(str(sid))
    accounted = sum(len(v) for v in buckets.values()) + len(missing)
    return {
        "total": len(ids),
        "ready": buckets[READINESS_READY],
        "failed": buckets[READINESS_FAILED],
        "excluded": buckets[READINESS_EXCLUDED],
        "pending": buckets[READINESS_PENDING],
        "missing": missing,
        "accounted_for": accounted == len(ids) and not missing,
        "coverage_complete": (
            not missing and not buckets[READINESS_PENDING] and not buckets[READINESS_FAILED]
        ),
    }


def build_complete_preparation_plan(
    db: Session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID | None = None,
    selected_source_ids: list | None = None,
    actor_user_id: UUID | None = None,
    owner_user_id: UUID | None = None,
    commit: bool = True,
) -> ProcessingPlan:
    """Mode A: the full sequential preparation chain before final synthesis."""
    plan = plans.create_plan(
        db, organization_id=organization_id, knowledge_object_id=knowledge_object_id,
        processing_mode=ProcessingMode.COMPLETE.value,
        selected_source_ids=list(selected_source_ids or []),
        processing_stages=list(COMPLETE_PREPARATION_STAGES),
        actor_user_id=actor_user_id, owner_user_id=owner_user_id, commit=False,
    )
    previous = None
    for stage in COMPLETE_PREPARATION_STAGES:
        plans.add_task(db, plan=plan, task_key=stage, stage=stage,
                       depends_on=[previous] if previous else [], commit=False)
        previous = stage
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def build_progressive_plan(
    db: Session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID | None = None,
    selected_source_ids: list | None = None,
    actor_user_id: UUID | None = None,
    owner_user_id: UUID | None = None,
    commit: bool = True,
) -> ProcessingPlan:
    """Mode B: per-source chains run independently, then evidence is reconciled."""
    source_ids = list(selected_source_ids or [])
    plan = plans.create_plan(
        db, organization_id=organization_id, knowledge_object_id=knowledge_object_id,
        processing_mode=ProcessingMode.PROGRESSIVE.value,
        selected_source_ids=source_ids,
        processing_stages=list(PROGRESSIVE_SOURCE_STAGES) + ["reconcile_evidence"],
        actor_user_id=actor_user_id, owner_user_id=owner_user_id, commit=False,
    )
    terminal_keys: list[str] = []
    for sid in source_ids:
        short = str(sid).replace("-", "")[:8]
        prev = None
        for stage in PROGRESSIVE_SOURCE_STAGES:
            key = f"{stage}:{short}"
            plans.add_task(db, plan=plan, task_key=key, stage=stage,
                           depends_on=[prev] if prev else [], commit=False)
            prev = key
        terminal_keys.append(prev)
    plans.add_task(db, plan=plan, task_key="reconcile_evidence", stage="reconcile_evidence",
                   depends_on=terminal_keys, commit=False)
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def switch_processing_mode(
    db: Session,
    plan: ProcessingPlan,
    *,
    new_mode: str,
    actor_user_id: UUID | None = None,
    commit: bool = True,
) -> ProcessingPlan:
    """Change processing mode only at a safe, documented boundary.

    Allowed only while the plan is DRAFT or PAUSED and no task is RUNNING.
    """
    if new_mode not in (ProcessingMode.COMPLETE.value, ProcessingMode.PROGRESSIVE.value):
        raise ValueError(f"Unknown processing mode: {new_mode}")
    if plan.execution_status not in SAFE_MODE_SWITCH_STATUSES:
        raise ValueError("Processing mode can only change while the plan is draft or paused")
    running = [t for t in plans.plan_tasks(db, plan) if t.status == ProcessingTaskStatus.RUNNING.value]
    if running:
        raise ValueError("Processing mode cannot change while tasks are running")
    old = plan.processing_mode
    plan.processing_mode = new_mode
    db.flush()
    record_audit_log(
        db, organization_id=plan.organization_id, user_id=actor_user_id,
        action="processing_plan.mode_changed", resource_type="processing_plan", resource_id=plan.id,
        old_value={"processing_mode": old}, new_value={"processing_mode": new_mode},
    )
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def provisional_synthesis_available(db: Session, plan: ProcessingPlan) -> bool:
    """Mode B may produce provisional synthesis once some evidence is ready."""
    if plan.processing_mode != ProcessingMode.PROGRESSIVE.value:
        return False
    return any(
        t.stage == "determine_evidence_eligibility" and t.status == ProcessingTaskStatus.SUCCEEDED.value
        for t in plans.plan_tasks(db, plan)
    )


def synthesis_is_provisional(db: Session, plan: ProcessingPlan) -> bool:
    """True when synthesis produced now would be provisional (Mode B, not yet reconciled)."""
    if plan.processing_mode != ProcessingMode.PROGRESSIVE.value:
        return False
    reconcile = next((t for t in plans.plan_tasks(db, plan) if t.task_key == "reconcile_evidence"), None)
    return reconcile is None or reconcile.status != ProcessingTaskStatus.SUCCEEDED.value
