"""Versioned processing plans + dependency-aware scheduling (master prompt section 8)."""
from __future__ import annotations

import uuid

import pytest
from datetime import datetime, timedelta, timezone

from app.models.processing_plan import ProcessingPlanStatus, ProcessingTaskStatus as T
from app.services import processing_plan_service as svc


def _ids(account):
    return uuid.UUID(account["organization"]["id"]), uuid.UUID(account["user"]["id"])


def _ko(client, account):
    r = client.post("/api/v1/knowledge", headers=account["headers"],
                    json={"canonical_name": f"Plan topic {uuid.uuid4()}", "object_type": "topic"})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def test_create_plan_versions_increment_per_knowledge_object(client, db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    ko_id = _ko(client, account)
    p1 = svc.create_plan(db_session, organization_id=org_id, knowledge_object_id=ko_id, actor_user_id=user_id)
    p2 = svc.create_plan(db_session, organization_id=org_id, knowledge_object_id=ko_id, actor_user_id=user_id)
    assert p1.plan_version == 1
    assert p2.plan_version == 2
    assert p1.execution_status == ProcessingPlanStatus.DRAFT.value
    assert p1.processing_mode == "complete"
    assert p1.integrity_verification_required is True
    assert p1.evidence_eligibility_required is True


def test_unknown_processing_mode_rejected(db_session, register_org):
    account = register_org()
    org_id, _ = _ids(account)
    try:
        svc.create_plan(db_session, organization_id=org_id, processing_mode="nope")
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_dependency_scheduling_waits_for_dependencies(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    extract = svc.add_task(db_session, plan=plan, task_key="extract", stage="extract")
    svc.add_task(db_session, plan=plan, task_key="normalize", stage="normalize", depends_on=["extract"])
    assert [t.task_key for t in svc.ready_tasks(db_session, plan)] == ["extract"]
    svc.start_task(db_session, extract)
    svc.complete_task(db_session, extract)
    assert [t.task_key for t in svc.ready_tasks(db_session, plan)] == ["normalize"]


def test_priority_ordering_of_ready_tasks(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    svc.add_task(db_session, plan=plan, task_key="low", stage="s", priority=1)
    svc.add_task(db_session, plan=plan, task_key="high", stage="s", priority=10)
    assert [t.task_key for t in svc.ready_tasks(db_session, plan)] == ["high", "low"]


def test_delayed_task_not_ready_until_not_before(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    svc.add_task(db_session, plan=plan, task_key="later", stage="s", not_before=future)
    assert svc.ready_tasks(db_session, plan) == []
    assert [t.task_key for t in svc.ready_tasks(db_session, plan, now=future + timedelta(minutes=1))] == ["later"]


def test_conditional_task_skipped_when_condition_not_met(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    extract = svc.add_task(db_session, plan=plan, task_key="extract", stage="extract", max_attempts=1)
    cond = svc.add_task(db_session, plan=plan, task_key="synthesize", stage="synthesize",
                        depends_on=["extract"], condition={"task": "extract", "status": "succeeded"})
    svc.start_task(db_session, extract)
    svc.fail_task(db_session, extract, error="boom")
    assert extract.status == T.FAILED.value
    assert svc.ready_tasks(db_session, plan) == []
    db_session.refresh(cond)
    assert cond.status == T.SKIPPED.value


def test_bounded_retries_then_terminal_failure(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = svc.add_task(db_session, plan=plan, task_key="t", stage="s", max_attempts=2)
    svc.start_task(db_session, task)
    svc.fail_task(db_session, task, error="e1")
    assert task.status == T.PENDING.value
    assert task.attempts == 1
    svc.start_task(db_session, task)
    svc.fail_task(db_session, task, error="e2")
    assert task.status == T.FAILED.value
    assert task.attempts == 2


def test_approval_start_pause_resume_cancel(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    svc.add_task(db_session, plan=plan, task_key="a", stage="s")
    try:
        svc.start_plan(db_session, plan)
        assert False, "start requires approval"
    except ValueError:
        pass
    svc.approve_plan(db_session, plan, actor_user_id=user_id, note="ok")
    assert plan.execution_status == ProcessingPlanStatus.APPROVED.value
    assert len(plan.user_approvals) == 1
    svc.start_plan(db_session, plan)
    assert plan.execution_status == ProcessingPlanStatus.RUNNING.value
    svc.pause_plan(db_session, plan)
    assert plan.execution_status == ProcessingPlanStatus.PAUSED.value
    svc.resume_plan(db_session, plan)
    assert plan.execution_status == ProcessingPlanStatus.RUNNING.value
    svc.cancel_plan(db_session, plan)
    assert plan.execution_status == ProcessingPlanStatus.CANCELLED.value
    assert svc.plan_tasks(db_session, plan)[0].status == T.CANCELLED.value


def test_manual_review_flow(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = svc.add_task(db_session, plan=plan, task_key="a", stage="s")
    svc.start_task(db_session, task)
    svc.request_review(db_session, task, note="needs human")
    assert task.status == T.NEEDS_REVIEW.value
    svc.resolve_review(db_session, task, approve=True)
    assert task.status == T.SUCCEEDED.value


def test_checkpoint_refs_recorded_on_complete(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = svc.add_task(db_session, plan=plan, task_key="a", stage="s")
    svc.start_task(db_session, task)
    svc.complete_task(db_session, task, result={"ok": True}, checkpoint_ref="ckpt-1")
    db_session.refresh(plan)
    assert task.checkpoint_ref == "ckpt-1"
    assert "ckpt-1" in plan.checkpoint_refs


def test_progress_and_dependency_map(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    svc.add_task(db_session, plan=plan, task_key="a", stage="s")
    svc.add_task(db_session, plan=plan, task_key="b", stage="s", depends_on=["a"])
    db_session.refresh(plan)
    assert plan.task_dependencies == {"a": [], "b": ["a"]}
    prog = svc.plan_progress(db_session, plan)
    assert prog["total_tasks"] == 2
    assert prog["pending_tasks"] == 2
    assert prog["percent_complete"] == 0.0


def test_get_plan_is_tenant_scoped(db_session, register_org):
    a = register_org()
    b = register_org()
    org_a, user_a = _ids(a)
    org_b, _ = _ids(b)
    plan = svc.create_plan(db_session, organization_id=org_a, actor_user_id=user_a)
    assert svc.get_plan(db_session, organization_id=org_a, plan_id=plan.id) is not None
    assert svc.get_plan(db_session, organization_id=org_b, plan_id=plan.id) is None


def test_refresh_plan_status_completes_when_all_tasks_terminal(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    svc.approve_plan(db_session, plan, actor_user_id=user_id)
    svc.start_plan(db_session, plan)
    task = svc.add_task(db_session, plan=plan, task_key="a", stage="s")
    svc.start_task(db_session, task)
    svc.complete_task(db_session, task)
    svc.refresh_plan_status(db_session, plan)
    assert plan.execution_status == ProcessingPlanStatus.COMPLETED.value

def test_lease_heartbeat_and_recovery_reclaims_expired_tasks(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = svc.add_task(db_session, plan=plan, task_key="a", stage="s", max_attempts=3)
    svc.start_task(db_session, task, lease_owner="worker-1", lease_seconds=60)
    assert task.lease_owner == "worker-1"
    assert task.lease_expires_at is not None
    before = task.lease_expires_at
    svc.heartbeat_task(db_session, task, lease_seconds=120)
    assert task.lease_expires_at > before
    assert svc.recover_plan(db_session, plan)["reclaimed"] == []
    future = task.lease_expires_at + timedelta(seconds=1)
    result = svc.recover_plan(db_session, plan, now=future)
    assert result["reclaimed"] == ["a"]
    assert task.status == T.PENDING.value
    assert task.attempts == 1
    assert task.lease_owner is None
    svc.start_task(db_session, task)
    svc.complete_task(db_session, task)
    assert task.status == T.SUCCEEDED.value


def test_recovery_marks_exhausted_task_failed(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = svc.create_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    task = svc.add_task(db_session, plan=plan, task_key="a", stage="s", max_attempts=1)
    svc.start_task(db_session, task, lease_owner="w", lease_seconds=1)
    future = task.lease_expires_at + timedelta(seconds=1)
    result = svc.recover_plan(db_session, plan, now=future)
    assert result["failed"] == ["a"]
    assert task.status == T.FAILED.value


def test_plan_transition_guards_rollback_and_review_failure(db_session, register_org):
    org, actor = _ids(register_org())
    plan = svc.create_plan(db_session, organization_id=org, actor_user_id=actor)
    assert "tasks" not in svc.serialize_plan(plan)
    assert svc.serialize_plan(plan, [])["tasks"] == []
    assert svc.refresh_plan_status(db_session, plan, commit=False).execution_status == ProcessingPlanStatus.DRAFT.value
    with pytest.raises(ValueError, match="running plan"):
        svc.pause_plan(db_session, plan)
    with pytest.raises(ValueError, match="paused plan"):
        svc.resume_plan(db_session, plan)
    task = svc.add_task(db_session, plan=plan, task_key="verify", stage="verify")
    svc.approve_plan(db_session, plan, actor_user_id=actor, commit=False)
    svc.start_plan(db_session, plan, commit=False)
    svc.pause_plan(db_session, plan, commit=False)
    svc.resume_plan(db_session, plan, commit=False)
    svc.approve_plan(db_session, plan, actor_user_id=actor, note="reviewed again", commit=False)
    assert plan.execution_status == ProcessingPlanStatus.RUNNING.value
    assert len(plan.user_approvals) == 2
    with pytest.raises(ValueError, match="not running"):
        svc.heartbeat_task(db_session, task)
    svc.start_task(db_session, task, lease_owner="worker-a", commit=False)
    with pytest.raises(ValueError, match="not pending"):
        svc.start_task(db_session, task, lease_owner="worker-b")
    svc.heartbeat_task(db_session, task, lease_seconds=120, commit=False)
    assert task.lease_expires_at == task.heartbeat_at + timedelta(seconds=120)
    [snapshot] = svc.serialize_plan(plan, [task])["tasks"]
    assert snapshot["lease_owner"] == "worker-a" and snapshot["attempts"] == 1
    assert snapshot["heartbeat_at"] == task.heartbeat_at.isoformat()
    assert snapshot["finished_at"] is None
    assert svc.refresh_plan_status(db_session, plan, commit=False).execution_status == ProcessingPlanStatus.RUNNING.value
    db_session.rollback()
    assert task.status == T.PENDING.value and task.attempts == 0
    assert plan.execution_status == ProcessingPlanStatus.DRAFT.value and not plan.user_approvals

    svc.approve_plan(db_session, plan, actor_user_id=actor)
    svc.start_plan(db_session, plan)
    svc.start_task(db_session, task)
    svc.request_review(db_session, task, commit=False)
    assert task.error is None and task.status == T.NEEDS_REVIEW.value
    svc.resolve_review(db_session, task, approve=False, commit=False)
    with pytest.raises(ValueError, match="not awaiting review"):
        svc.resolve_review(db_session, task, approve=True)
    svc.refresh_plan_status(db_session, plan, commit=False)
    db_session.commit()
    db_session.refresh(plan)
    assert plan.execution_status == ProcessingPlanStatus.FAILED.value
    assert task.status == T.FAILED.value and task.finished_at is not None


def test_waiting_conditions_recovery_and_partial_cancel_preserve_completed_work(db_session, register_org):
    org, actor = _ids(register_org())
    plan = svc.create_plan(db_session, organization_id=org, actor_user_id=actor)
    gate = svc.add_task(db_session, plan=plan, task_key="gate", stage="check")
    waiting = svc.add_task(db_session, plan=plan, task_key="later", stage="check", condition={"task": "absent"})
    work = svc.add_task(db_session, plan=plan, task_key="work", stage="run", condition={"task": "gate"},
                        max_attempts=2)
    svc.approve_plan(db_session, plan, actor_user_id=actor)
    svc.start_plan(db_session, plan)
    assert svc.ready_tasks(db_session, plan) == [gate]
    svc.start_task(db_session, gate)
    assert svc.ready_tasks(db_session, plan) == []
    svc.complete_task(db_session, gate, result={"ok": True}, checkpoint_ref="batch", commit=False)
    assert svc.ready_tasks(db_session, plan) == [work]
    svc.start_task(db_session, work, lease_owner="expired", lease_seconds=10, commit=False)
    assert svc.recover_plan(db_session, plan, now=work.lease_expires_at, commit=False) == {
        "reclaimed": ["work"], "failed": [],
    }
    assert work.lease_owner is None and work.status == T.PENDING.value
    assert gate.status == T.SUCCEEDED.value and waiting.status == T.PENDING.value
    svc.start_task(db_session, work, commit=False)
    svc.complete_task(db_session, work, checkpoint_ref="batch", commit=False)
    svc.cancel_plan(db_session, plan, commit=False)
    svc.refresh_plan_status(db_session, plan, commit=False)
    db_session.commit()
    db_session.refresh(plan)
    assert plan.execution_status == ProcessingPlanStatus.CANCELLED.value
    assert plan.checkpoint_refs == ["batch"]
    assert waiting.status == T.CANCELLED.value and waiting.finished_at is not None
    assert gate.status == work.status == T.SUCCEEDED.value
    assert gate.result == {"ok": True} and work.attempts == 2


def test_failed_attempt_rolls_back_with_its_transaction(db_session, register_org):
    org, actor = _ids(register_org())
    plan = svc.create_plan(db_session, organization_id=org, actor_user_id=actor)
    task = svc.add_task(db_session, plan=plan, task_key="retry", stage="run", max_attempts=2)
    svc.start_task(db_session, task)
    svc.fail_task(db_session, task, error="transient", commit=False)
    assert task.status == T.PENDING.value and task.error == "transient"
    db_session.rollback()
    assert task.status == T.RUNNING.value and task.error is None and task.attempts == 1
