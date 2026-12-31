"""Versioned processing plans and dependency-aware scheduling (master prompt section 8).

The plan is the durable record of a substantial research or knowledge-generation
operation: version, selected sources, processing mode, stages, task dependencies,
integrity/eligibility requirements, retry policy, priority, approvals, execution
status and checkpoint references.

Scheduling is dependency-aware: a task becomes ready only when every task in
``depends_on`` has SUCCEEDED (or been SKIPPED). Independent tasks may run
concurrently. The primitives here also cover priority ordering, delayed /
scheduled execution (``not_before``), conditional execution (``condition``),
bounded retries, failed-task recovery, pause/resume, cancellation and manual
review.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.processing_plan import (
    PROCESSING_MODES,
    TERMINAL_TASK_STATUSES,
    ProcessingMode,
    ProcessingPlan,
    ProcessingPlanStatus,
    ProcessingTask,
    ProcessingTaskStatus,
)
from app.services.audit import record_audit_log

_SUCCEEDED = ProcessingTaskStatus.SUCCEEDED.value
_SKIPPED = ProcessingTaskStatus.SKIPPED.value
_FAILED = ProcessingTaskStatus.FAILED.value
_CANCELLED = ProcessingTaskStatus.CANCELLED.value
_PENDING = ProcessingTaskStatus.PENDING.value
_RUNNING = ProcessingTaskStatus.RUNNING.value
_NEEDS_REVIEW = ProcessingTaskStatus.NEEDS_REVIEW.value
_TERMINAL = frozenset(TERMINAL_TASK_STATUSES)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value):  # noqa: ANN001
    return value.isoformat() if value is not None else None


def serialize_task(task: ProcessingTask) -> dict:
    return {
        "id": str(task.id),
        "task_key": task.task_key,
        "stage": task.stage,
        "status": task.status,
        "depends_on": list(task.depends_on or []),
        "priority": task.priority,
        "attempts": task.attempts,
        "max_attempts": task.max_attempts,
        "not_before": _iso(task.not_before),
        "condition": task.condition,
        "checkpoint_ref": task.checkpoint_ref,
        "result": task.result,
        "error": task.error,
        "lease_owner": task.lease_owner,
        "lease_expires_at": _iso(task.lease_expires_at),
        "heartbeat_at": _iso(task.heartbeat_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
    }


def serialize_plan(plan: ProcessingPlan, tasks: list[ProcessingTask] | None = None) -> dict:
    out = {
        "id": str(plan.id),
        "knowledge_object_id": str(plan.knowledge_object_id) if plan.knowledge_object_id else None,
        "job_id": plan.job_id,
        "plan_version": plan.plan_version,
        "processing_mode": plan.processing_mode,
        "selected_source_ids": list(plan.selected_source_ids or []),
        "processing_stages": list(plan.processing_stages or []),
        "task_dependencies": dict(plan.task_dependencies or {}),
        "integrity_verification_required": plan.integrity_verification_required,
        "evidence_eligibility_required": plan.evidence_eligibility_required,
        "retry_policy": dict(plan.retry_policy or {}),
        "priority": plan.priority,
        "user_approvals": list(plan.user_approvals or []),
        "execution_status": plan.execution_status,
        "checkpoint_refs": list(plan.checkpoint_refs or []),
    }
    if tasks is not None:
        out["tasks"] = [serialize_task(t) for t in tasks]
    return out


def get_plan(db: Session, *, organization_id: UUID, plan_id: UUID) -> ProcessingPlan | None:
    return db.execute(
        select(ProcessingPlan).where(
            ProcessingPlan.id == plan_id,
            ProcessingPlan.organization_id == organization_id,
        )
    ).scalar_one_or_none()


def plan_tasks(db: Session, plan: ProcessingPlan) -> list[ProcessingTask]:
    return list(db.execute(
        select(ProcessingTask)
        .where(ProcessingTask.plan_id == plan.id, ProcessingTask.organization_id == plan.organization_id)
        .order_by(ProcessingTask.created_at, ProcessingTask.task_key)
    ).scalars().all())


def create_plan(
    db: Session,
    *,
    organization_id: UUID,
    knowledge_object_id: UUID | None = None,
    job_id: str | None = None,
    processing_mode: str = ProcessingMode.COMPLETE.value,
    selected_source_ids: list | None = None,
    processing_stages: list | None = None,
    retry_policy: dict | None = None,
    priority: int = 0,
    integrity_verification_required: bool = True,
    evidence_eligibility_required: bool = True,
    owner_user_id: UUID | None = None,
    actor_user_id: UUID | None = None,
    commit: bool = True,
) -> ProcessingPlan:
    if processing_mode not in PROCESSING_MODES:
        raise ValueError(f"Unknown processing mode: {processing_mode}")
    version = 1
    if knowledge_object_id is not None:
        current = db.scalar(
            select(func.max(ProcessingPlan.plan_version)).where(
                ProcessingPlan.organization_id == organization_id,
                ProcessingPlan.knowledge_object_id == knowledge_object_id,
            )
        )
        version = (current or 0) + 1
    plan = ProcessingPlan(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        knowledge_object_id=knowledge_object_id,
        job_id=job_id,
        plan_version=version,
        processing_mode=processing_mode,
        selected_source_ids=list(selected_source_ids or []),
        processing_stages=list(processing_stages or []),
        retry_policy=dict(retry_policy or {}),
        priority=priority,
        integrity_verification_required=integrity_verification_required,
        evidence_eligibility_required=evidence_eligibility_required,
        execution_status=ProcessingPlanStatus.DRAFT.value,
        created_by_user_id=actor_user_id,
    )
    db.add(plan)
    db.flush()
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="processing_plan.created", resource_type="processing_plan", resource_id=plan.id,
        new_value={"plan_version": plan.plan_version, "processing_mode": plan.processing_mode},
    )
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def _refresh_dependencies(db: Session, plan: ProcessingPlan) -> None:
    tasks = db.execute(
        select(ProcessingTask).where(ProcessingTask.plan_id == plan.id)
    ).scalars().all()
    plan.task_dependencies = {t.task_key: list(t.depends_on or []) for t in tasks}
    db.flush()


def add_task(
    db: Session,
    *,
    plan: ProcessingPlan,
    task_key: str,
    stage: str,
    depends_on: list | None = None,
    priority: int = 0,
    max_attempts: int | None = None,
    not_before: datetime | None = None,
    condition: dict | None = None,
    commit: bool = True,
) -> ProcessingTask:
    default_attempts = int((plan.retry_policy or {}).get("max_attempts", 3))
    task = ProcessingTask(
        organization_id=plan.organization_id,
        plan_id=plan.id,
        task_key=task_key,
        stage=stage,
        status=_PENDING,
        depends_on=list(depends_on or []),
        priority=priority,
        max_attempts=max_attempts if max_attempts is not None else default_attempts,
        not_before=not_before,
        condition=condition,
    )
    db.add(task)
    db.flush()
    _refresh_dependencies(db, plan)
    if commit:
        db.commit()
        db.refresh(task)
    return task


def _condition_verdict(task: ProcessingTask, by_key: dict[str, ProcessingTask]) -> str:
    """Conditional execution: 'ok', 'wait' or 'skip' for a task's condition rule."""
    cond = task.condition
    if not cond:
        return "ok"
    ref = by_key.get(cond.get("task"))
    if ref is None:
        return "wait"
    expected = cond.get("status", _SUCCEEDED)
    if ref.status in _TERMINAL:
        return "ok" if ref.status == expected else "skip"
    return "wait"


def ready_tasks(db: Session, plan: ProcessingPlan, *, now: datetime | None = None) -> list[ProcessingTask]:
    """Tasks that may start now: pending, dependencies satisfied, condition met, delay elapsed."""
    now = now or _now()
    tasks = plan_tasks(db, plan)
    by_key = {t.task_key: t for t in tasks}
    out: list[ProcessingTask] = []
    changed = False
    for task in tasks:
        if task.status != _PENDING:
            continue
        verdict = _condition_verdict(task, by_key)
        if verdict == "skip":
            task.status = _SKIPPED
            task.finished_at = now
            changed = True
            continue
        if verdict == "wait":
            continue
        deps = list(task.depends_on or [])
        if any(
            by_key.get(d) is None or by_key[d].status not in (_SUCCEEDED, _SKIPPED)
            for d in deps
        ):
            continue
        if task.not_before is not None and task.not_before > now:
            continue
        out.append(task)
    if changed:
        db.flush()
    out.sort(key=lambda t: (-t.priority, t.created_at or now, t.task_key))
    return out


def start_task(db: Session, task: ProcessingTask, *, lease_owner: str | None = None,
               lease_seconds: int | None = None, commit: bool = True) -> ProcessingTask:
    if task.status != _PENDING:
        raise ValueError(f"Task {task.task_key} is {task.status}, not pending")
    now = _now()
    task.status = _RUNNING
    task.attempts = (task.attempts or 0) + 1
    task.started_at = now
    task.error = None
    task.lease_owner = lease_owner
    task.lease_expires_at = now + timedelta(seconds=lease_seconds or 900)
    task.heartbeat_at = now
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    return task


def heartbeat_task(db: Session, task: ProcessingTask, *, lease_seconds: int | None = None,
                   commit: bool = True) -> ProcessingTask:
    """Worker heartbeat: extend the task lease while the worker is alive."""
    if task.status != _RUNNING:
        raise ValueError(f"Task {task.task_key} is {task.status}, not running")
    now = _now()
    task.heartbeat_at = now
    task.lease_expires_at = now + timedelta(seconds=lease_seconds or 900)
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    return task


def recover_plan(db: Session, plan: ProcessingPlan, *, now: datetime | None = None,
                 commit: bool = True) -> dict:
    """Recovery reconciliation: reclaim RUNNING tasks whose lease has expired.

    A task whose lease expired is returned to PENDING so it resumes from its
    last checkpoint (attempts preserved); if its attempts are exhausted it
    becomes terminal FAILED. Completed work is never repeated.
    """
    now = now or _now()
    reclaimed: list[str] = []
    failed: list[str] = []
    for task in plan_tasks(db, plan):
        if task.status != _RUNNING:
            continue
        expires = task.lease_expires_at or task.started_at
        if expires is not None and expires > now:
            continue
        task.lease_owner = None
        task.lease_expires_at = None
        task.started_at = None
        if (task.attempts or 0) >= (task.max_attempts or 1):
            task.status = _FAILED
            task.finished_at = now
            failed.append(task.task_key)
        else:
            task.status = _PENDING
            reclaimed.append(task.task_key)
    db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return {"reclaimed": reclaimed, "failed": failed}


def complete_task(
    db: Session,
    task: ProcessingTask,
    *,
    result: dict | None = None,
    checkpoint_ref: str | None = None,
    commit: bool = True,
) -> ProcessingTask:
    task.status = _SUCCEEDED
    task.finished_at = _now()
    if result is not None:
        task.result = result
    if checkpoint_ref is not None:
        task.checkpoint_ref = checkpoint_ref
        plan = db.get(ProcessingPlan, task.plan_id)
        if plan is not None:
            refs = list(plan.checkpoint_refs or [])
            if checkpoint_ref not in refs:
                refs.append(checkpoint_ref)
            plan.checkpoint_refs = refs
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    return task


def fail_task(db: Session, task: ProcessingTask, *, error: str, commit: bool = True) -> ProcessingTask:
    """Bounded retry: back to PENDING while attempts remain, else terminal FAILED."""
    task.error = error
    if (task.attempts or 0) < (task.max_attempts or 1):
        task.status = _PENDING
        task.started_at = None
    else:
        task.status = _FAILED
        task.finished_at = _now()
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    return task


def request_review(db: Session, task: ProcessingTask, *, note: str | None = None,
                   commit: bool = True) -> ProcessingTask:
    task.status = _NEEDS_REVIEW
    if note:
        task.error = note
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    return task


def resolve_review(db: Session, task: ProcessingTask, *, approve: bool,
                   commit: bool = True) -> ProcessingTask:
    if task.status != _NEEDS_REVIEW:
        raise ValueError(f"Task {task.task_key} is not awaiting review")
    task.status = _SUCCEEDED if approve else _FAILED
    task.finished_at = _now()
    db.flush()
    if commit:
        db.commit()
        db.refresh(task)
    return task


def approve_plan(db: Session, plan: ProcessingPlan, *, actor_user_id: UUID,
                 note: str | None = None, commit: bool = True) -> ProcessingPlan:
    approvals = list(plan.user_approvals or [])
    approvals.append({"user_id": str(actor_user_id), "approved_at": _now().isoformat(), "note": note})
    plan.user_approvals = approvals
    if plan.execution_status == ProcessingPlanStatus.DRAFT.value:
        plan.execution_status = ProcessingPlanStatus.APPROVED.value
    db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def start_plan(db: Session, plan: ProcessingPlan, *, commit: bool = True) -> ProcessingPlan:
    if plan.execution_status != ProcessingPlanStatus.APPROVED.value:
        raise ValueError("A processing plan must be approved before it can start")
    plan.execution_status = ProcessingPlanStatus.RUNNING.value
    db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def pause_plan(db: Session, plan: ProcessingPlan, *, commit: bool = True) -> ProcessingPlan:
    if plan.execution_status != ProcessingPlanStatus.RUNNING.value:
        raise ValueError("Only a running plan can be paused")
    plan.execution_status = ProcessingPlanStatus.PAUSED.value
    db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def resume_plan(db: Session, plan: ProcessingPlan, *, commit: bool = True) -> ProcessingPlan:
    if plan.execution_status != ProcessingPlanStatus.PAUSED.value:
        raise ValueError("Only a paused plan can be resumed")
    plan.execution_status = ProcessingPlanStatus.RUNNING.value
    db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def cancel_plan(db: Session, plan: ProcessingPlan, *, commit: bool = True) -> ProcessingPlan:
    plan.execution_status = ProcessingPlanStatus.CANCELLED.value
    for task in plan_tasks(db, plan):
        if task.status in (_PENDING, _RUNNING):
            task.status = _CANCELLED
            task.finished_at = _now()
    db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def refresh_plan_status(db: Session, plan: ProcessingPlan, *, commit: bool = True) -> ProcessingPlan:
    """Move a running plan to a terminal status once every task is terminal."""
    tasks = plan_tasks(db, plan)
    if tasks:
        states = {t.status for t in tasks}
        if states <= _TERMINAL:
            if _FAILED in states:
                plan.execution_status = ProcessingPlanStatus.FAILED.value
            elif _CANCELLED in states:
                plan.execution_status = ProcessingPlanStatus.CANCELLED.value
            else:
                plan.execution_status = ProcessingPlanStatus.COMPLETED.value
            db.flush()
    if commit:
        db.commit()
        db.refresh(plan)
    return plan


def plan_progress(db: Session, plan: ProcessingPlan) -> dict:
    tasks = plan_tasks(db, plan)
    counts: dict[str, int] = {}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    total = len(tasks)
    done = counts.get(_SUCCEEDED, 0) + counts.get(_SKIPPED, 0)
    return {
        "total_tasks": total,
        "completed_tasks": done,
        "pending_tasks": counts.get(_PENDING, 0),
        "running_tasks": counts.get(_RUNNING, 0),
        "failed_tasks": counts.get(_FAILED, 0),
        "needs_review_tasks": counts.get(_NEEDS_REVIEW, 0),
        "percent_complete": round(100.0 * done / total, 2) if total else 0.0,
    }
