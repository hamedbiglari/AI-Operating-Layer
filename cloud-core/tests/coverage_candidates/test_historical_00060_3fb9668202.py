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
from app.models.knowledge_object import KnowledgeObject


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
        user = User(organization_id=tenant.id, email=f"{uuid4().hex}@example.invalid", name="Owner")
        db_session.add(user)
        db_session.flush()
        topic = KnowledgeObject(organization_id=tenant.id, owner_user_id=user.id,
                                canonical_name="Cancellation topic", slug="cancellation", object_type="topic")
        db_session.add(topic)
        db_session.flush()
        user._test_topic_id = topic.id
        user._test_policy_id = policy.id
        policy._test_user_id = user.id
        policy._test_topic_id = topic.id
        return user, policy

    return create


def add_job(db, policy, key, status):
    job = AIJob(
        organization_id=policy.organization_id,
        policy_id=policy.id,
        created_by_user_id=policy._test_user_id, knowledge_object_id=policy._test_topic_id, stage="synthesis",
        job_key=key,
        goal="Synthesize evidence",
        status=status,
    )
    db.add(job)
    return job


def add_run(db, user, status, keys):
    run = SynthesisRun(
        organization_id=user.organization_id,
        created_by_user_id=user.id, knowledge_object_id=user._test_topic_id, policy_id=user._test_policy_id,
        task="Synthesize evidence",
        prompt_version="regression-test",
        status=status,
        failure_reason="Previous attempt failed" if status == "failed" else None,
        ai_job_keys=list(keys),
    )
    db.add(run)
    db.flush()
    from app.models.ai_center import AIJob
    for i, key in enumerate(keys):
        job = db.execute(select(AIJob).where(AIJob.organization_id == user.organization_id,
                                             AIJob.job_key == key)).scalar_one_or_none()
        if job is not None:
            job.job_key = f"synthesis-{run.id}-{key}"
            keys[i] = job.job_key
    run.ai_job_keys = list(keys)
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
    expected_keys = [f"synthesis-{run.id}-queued-job", f"synthesis-{run.id}-running-job", "missing-job", foreign_job.job_key]
    expected_keys.extend(f"synthesis-{run.id}-terminal-{status}" for _, status in terminal_jobs)
    assert result["ai_job_keys"] == run.ai_job_keys == expected_keys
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
        (f"synthesis-{run.id}-queued-job", "cancel"),
        (f"synthesis-{run.id}-running-job", "cancel"),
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
