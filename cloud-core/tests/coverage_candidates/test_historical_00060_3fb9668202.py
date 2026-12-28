"""Database regressions for synthesis run cancellation."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.synthesis import cancel
from app.models.ai_center import AIJob, AIRoutingPolicy, AIWorkingMemory
from app.models.organization import Organization
from app.models.synthesis import SynthesisRun
from app.models.user import User


@pytest.fixture
def make_tenant(db_session):
    def create():
        tenant = Organization(name="Synthesis cancellation", slug=f"cancel-{uuid4().hex}")
        db_session.add(tenant)
        db_session.flush()
        policy = AIRoutingPolicy(
            organization_id=tenant.id, name="Cancellation test policy", mode="manual_single"
        )
        db_session.add(policy)
        db_session.flush()
        return User(organization_id=tenant.id), policy

    return create


def add_job(db, policy, key, status):
    job = AIJob(
        organization_id=policy.organization_id,
        policy_id=policy.id,
        job_key=key,
        goal="Synthesize evidence",
        status=status,
    )
    db.add(job)
    return job


def add_run(db, user, status, keys):
    run = SynthesisRun(
        organization_id=user.organization_id,
        task="Synthesize evidence",
        prompt_version="regression-test",
        status=status,
        failure_reason="Previous attempt failed" if status == "failed" else None,
        ai_job_keys=keys,
    )
    db.add(run)
    db.flush()
    return run


def control_records(db, organization_id):
    statement = select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id == organization_id,
        AIWorkingMemory.kind == "next_action",
    )
    return db.scalars(statement).all()


def test_cancel_updates_active_jobs_and_ignores_terminal_and_missing_jobs(db_session, make_tenant):
    user, policy = make_tenant()
    foreign_user, foreign_policy = make_tenant()
    queued = add_job(db_session, policy, "queued-job", "queued")
    running = add_job(db_session, policy, "running-job", "running")
    terminal_jobs = [
        (add_job(db_session, policy, f"terminal-{status}", status), status)
        for status in ("completed", "completed_with_failures", "cancelled")
    ]
    foreign_job = add_job(db_session, foreign_policy, "foreign-only-job", "queued")
    keys = [queued.job_key, running.job_key, "missing-job", foreign_job.job_key]
    keys.extend(job.job_key for job, _ in terminal_jobs)
    run = add_run(db_session, user, "running", keys)
    db_session.commit()

    result = cancel(run.id, user=user, db=db_session)

    db_session.refresh(run)
    assert result["id"] == str(run.id)
    assert result["status"] == run.status == "cancelled"
    assert result["ai_job_keys"] == run.ai_job_keys == keys
    expected_jobs = [
        (queued, "cancelled"),
        (running, "cancel_requested"),
        (foreign_job, "queued"),
        *terminal_jobs,
    ]
    for job, expected_status in expected_jobs:
        db_session.refresh(job)
        assert job.status == expected_status, job.job_key

    records = control_records(db_session, user.organization_id)
    assert sorted((row.job_key, row.content["action"]) for row in records) == [
        ("queued-job", "cancel"),
        ("running-job", "cancel"),
    ]
    assert control_records(db_session, foreign_user.organization_id) == []


def test_cancel_planned_run_without_jobs(db_session, make_tenant):
    user, _ = make_tenant()
    run = add_run(db_session, user, "planned", [])
    db_session.commit()

    result = cancel(run.id, user=user, db=db_session)

    db_session.refresh(run)
    assert result["status"] == run.status == "cancelled"
    assert result["ai_job_keys"] == []
    assert control_records(db_session, user.organization_id) == []


@pytest.mark.parametrize("status", ["completed", "completed_with_gaps", "failed", "cancelled"])
def test_cancel_rejects_terminal_run_without_touching_linked_job(db_session, make_tenant, status):
    user, policy = make_tenant()
    job = add_job(db_session, policy, "linked-job", "queued")
    run = add_run(db_session, user, status, [job.job_key])
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        cancel(run.id, user=user, db=db_session)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == f"A {status} run cannot be cancelled."
    db_session.refresh(run)
    db_session.refresh(job)
    assert run.status == status
    assert job.status == "queued"
    assert control_records(db_session, user.organization_id) == []


def test_cancel_rejects_run_owned_by_another_tenant(db_session, make_tenant):
    caller, _ = make_tenant()
    owner, policy = make_tenant()
    job = add_job(db_session, policy, "owner-job", "queued")
    run = add_run(db_session, owner, "queued", [job.job_key])
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        cancel(run.id, user=caller, db=db_session)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Synthesis run not found."
    db_session.refresh(run)
    db_session.refresh(job)
    assert run.status == "queued"
    assert job.status == "queued"
    assert control_records(db_session, owner.organization_id) == []
