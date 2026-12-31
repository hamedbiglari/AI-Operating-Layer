"""Versioned processing plans + dependency-aware scheduling (master prompt section 8)."""
from __future__ import annotations

import uuid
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
