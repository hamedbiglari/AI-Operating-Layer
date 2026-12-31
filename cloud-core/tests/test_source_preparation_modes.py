"""Source preparation modes A/B (master prompt section 7)."""
from __future__ import annotations

import uuid

from app.models.processing_plan import ProcessingPlanStatus, ProcessingTaskStatus as T
from app.models.source import Source
from app.services import processing_plan_service as plans
from app.services import source_preparation_service as prep


def _ids(account):
    return uuid.UUID(account["organization"]["id"]), uuid.UUID(account["user"]["id"])


def _source(client, account, title="Paper"):
    r = client.post("/api/v1/sources", headers=account["headers"],
                    json={"source_type": "scientific_paper", "title": title})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_mode_a_plan_is_a_sequential_chain_with_all_stages(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = prep.build_complete_preparation_plan(
        db_session, organization_id=org_id, actor_user_id=user_id, selected_source_ids=[])
    assert plan.processing_mode == "complete"
    assert plan.processing_stages == list(prep.COMPLETE_PREPARATION_STAGES)
    tasks = plans.plan_tasks(db_session, plan)
    assert [t.task_key for t in tasks] == list(prep.COMPLETE_PREPARATION_STAGES)
    assert tasks[0].depends_on == []
    for prev, cur in zip(tasks, tasks[1:]):
        assert cur.depends_on == [prev.task_key]
    ready = [t.task_key for t in plans.ready_tasks(db_session, plan)]
    assert ready == ["register_sources"]


def test_mode_b_runs_sources_independently_then_reconciles(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    src_ids = []
    for i in range(2):
        src = Source(organization_id=org_id, owner_user_id=user_id,
                     source_type="scientific_paper", title=f"Progressive {i} {uuid.uuid4()}")
        db_session.add(src)
        db_session.flush()
        src_ids.append(str(src.id))
    plan = prep.build_progressive_plan(
        db_session, organization_id=org_id, actor_user_id=user_id, selected_source_ids=src_ids)
    assert plan.processing_mode == "progressive"
    tasks = plans.plan_tasks(db_session, plan)
    reconcile = next(t for t in tasks if t.task_key == "reconcile_evidence")
    assert len(reconcile.depends_on) == 2
    ready = {t.task_key for t in plans.ready_tasks(db_session, plan)}
    assert ready == {f"extract_content:{s.replace('-', '')[:8]}" for s in src_ids}


def test_source_readiness_accounts_for_every_selected_source(client, db_session, register_org):
    account = register_org()
    org_id, _ = _ids(account)
    ready_id = _source(client, account, "ready")
    retracted_id = _source(client, account, "retracted")
    pending_id = _source(client, account, "pending")

    ready = db_session.get(Source, uuid.UUID(ready_id))
    ready.publication_integrity_status = "not_retracted"
    ready.scientific_evidence_eligible = True
    retracted = db_session.get(Source, uuid.UUID(retracted_id))
    retracted.publication_integrity_status = "retracted"
    retracted.scientific_evidence_eligible = False
    db_session.flush()

    summary = prep.source_readiness(db_session, organization_id=org_id,
                                    source_ids=[ready_id, retracted_id, pending_id])
    assert summary["total"] == 3
    assert summary["ready"] == [ready_id]
    assert summary["excluded"] == [retracted_id]
    assert summary["pending"] == [pending_id]
    assert summary["failed"] == []
    assert summary["accounted_for"] is True
    assert summary["coverage_complete"] is False


def test_readiness_missing_source_is_never_silent(client, db_session, register_org):
    account = register_org()
    org_id, _ = _ids(account)
    sid = _source(client, account, "only")
    ghost = str(uuid.uuid4())
    summary = prep.source_readiness(db_session, organization_id=org_id, source_ids=[sid, ghost])
    assert summary["missing"] == [ghost]
    assert summary["accounted_for"] is False
    assert summary["coverage_complete"] is False


def test_switch_processing_mode_only_at_safe_boundary(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    plan = prep.build_complete_preparation_plan(db_session, organization_id=org_id, actor_user_id=user_id)
    prep.switch_processing_mode(db_session, plan, new_mode="progressive", actor_user_id=user_id)
    assert plan.processing_mode == "progressive"

    plans.approve_plan(db_session, plan, actor_user_id=user_id)
    plans.start_plan(db_session, plan)
    try:
        prep.switch_processing_mode(db_session, plan, new_mode="complete", actor_user_id=user_id)
        assert False, "running plan cannot switch mode"
    except ValueError:
        pass

    plan.execution_status = ProcessingPlanStatus.PAUSED.value
    first = plans.plan_tasks(db_session, plan)[0]
    plans.start_task(db_session, first)
    try:
        prep.switch_processing_mode(db_session, plan, new_mode="complete", actor_user_id=user_id)
        assert False, "running task blocks mode switch"
    except ValueError:
        pass


def test_provisional_synthesis_flags_for_mode_b(db_session, register_org):
    account = register_org()
    org_id, user_id = _ids(account)
    src = Source(organization_id=org_id, owner_user_id=user_id,
                 source_type="scientific_paper", title=f"Progressive {uuid.uuid4()}")
    db_session.add(src)
    db_session.flush()
    plan = prep.build_progressive_plan(
        db_session, organization_id=org_id, actor_user_id=user_id, selected_source_ids=[str(src.id)])
    assert prep.provisional_synthesis_available(db_session, plan) is False
    assert prep.synthesis_is_provisional(db_session, plan) is True

    tasks = plans.plan_tasks(db_session, plan)
    for task in tasks:
        if task.stage == "determine_evidence_eligibility":
            plans.start_task(db_session, task)
            plans.complete_task(db_session, task)
    assert prep.provisional_synthesis_available(db_session, plan) is True
    assert prep.synthesis_is_provisional(db_session, plan) is True

    reconcile = next(t for t in plans.plan_tasks(db_session, plan) if t.task_key == "reconcile_evidence")
    plans.start_task(db_session, reconcile)
    plans.complete_task(db_session, reconcile)
    assert prep.synthesis_is_provisional(db_session, plan) is False
