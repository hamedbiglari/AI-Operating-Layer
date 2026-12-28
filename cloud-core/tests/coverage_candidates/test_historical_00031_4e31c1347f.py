from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.synthesis import SynthesisRun
from app.workers.tasks import advance_synthesis_run


@pytest.fixture
def enqueued_runs(monkeypatch):
    run_ids = []
    monkeypatch.setattr(advance_synthesis_run, "delay", run_ids.append)
    return run_ids


@pytest.fixture
def make_run(db_session, register_org):
    owner = register_org()
    organization_id = UUID(owner["organization"]["id"])

    def create(*, run_status, failure_reason, job_status=None):
        jobs = []
        if job_status is not None:
            policy = AIRoutingPolicy(
                organization_id=organization_id,
                name="Synthesis resume policy",
                mode="manual_single",
            )
            db_session.add(policy)
            db_session.flush()
            jobs = [
                AIJob(
                    organization_id=organization_id,
                    job_key=job_key,
                    goal="Synthesize evidence",
                    policy_id=policy.id,
                    status=status,
                )
                for job_key, status in (("map", "completed"), ("reduce", job_status))
            ]
            db_session.add_all(jobs)

        run = SynthesisRun(
            organization_id=organization_id,
            task="Synthesize evidence",
            prompt_version="v4.0",
            status=run_status,
            failure_reason=failure_reason,
            current_stage="reduce" if jobs else None,
            ai_job_keys=[job.job_key for job in jobs],
        )
        db_session.add(run)
        db_session.commit()
        return owner["headers"], run.id, organization_id

    return create


def _job_statuses(db_session, organization_id):
    return dict(
        db_session.execute(
            select(AIJob.job_key, AIJob.status).where(
                AIJob.organization_id == organization_id
            )
        ).all()
    )


def test_resume_rejects_a_run_blocked_before_any_job(
    client, db_session, make_run, enqueued_runs
):
    reason = "Call budget exhausted during planning"
    headers, run_id, organization_id = make_run(
        run_status="blocked", failure_reason=reason
    )

    response = client.post(f"/api/v1/synthesis/runs/{run_id}/resume", headers=headers)

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {
        "code": "CONFLICT",
        "message": "This run never started (blocked before any model call); create a new run.",
    }
    db_session.expire_all()
    run = db_session.get(SynthesisRun, run_id)
    assert (run.status, run.failure_reason, run.ai_job_keys) == ("blocked", reason, [])
    assert _job_statuses(db_session, organization_id) == {}
    assert enqueued_runs == []


def test_resume_rejects_a_completed_run_with_job_history(
    client, db_session, make_run, enqueued_runs
):
    headers, run_id, organization_id = make_run(
        run_status="completed", failure_reason=None, job_status="completed"
    )

    response = client.post(f"/api/v1/synthesis/runs/{run_id}/resume", headers=headers)

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {
        "code": "CONFLICT",
        "message": "A completed run cannot be resumed.",
    }
    db_session.expire_all()
    run = db_session.get(SynthesisRun, run_id)
    assert (run.status, run.failure_reason, run.ai_job_keys) == (
        "completed", None, ["map", "reduce"]
    )
    assert _job_statuses(db_session, organization_id) == {
        "map": "completed",
        "reduce": "completed",
    }
    assert enqueued_runs == []


@pytest.mark.parametrize(
    ("run_status", "job_status", "expected_job_status"),
    [
        ("blocked", "blocked", "queued"),
        ("queued", "paused", "queued"),
        ("running", "running", "running"),
    ],
)
def test_resume_queues_run_and_only_requeues_a_stopped_current_job(
    client,
    db_session,
    make_run,
    enqueued_runs,
    run_status,
    job_status,
    expected_job_status,
):
    headers, run_id, organization_id = make_run(
        run_status=run_status,
        failure_reason="Previous provider interruption",
        job_status=job_status,
    )

    response = client.post(f"/api/v1/synthesis/runs/{run_id}/resume", headers=headers)

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["id"] == str(run_id)
    assert body["status"] == "queued"
    assert body["failure_reason"] is None
    assert body["current_stage"] == "reduce"
    assert body["ai_job_keys"] == ["map", "reduce"]
    assert enqueued_runs == [str(run_id)]

    db_session.expire_all()
    run = db_session.get(SynthesisRun, run_id)
    assert (run.status, run.failure_reason) == ("queued", None)
    assert _job_statuses(db_session, organization_id) == {
        "map": "completed",
        "reduce": expected_job_status,
    }
