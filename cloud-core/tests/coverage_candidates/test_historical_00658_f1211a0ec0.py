"""
Regression tests for app.services.stage_events.start_run.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models.enums import SyncJobStageKey, SyncJobStageState, SyncJobStatus, SyncJobType
from app.models.sync_job import SyncJob
from app.models.sync_job_stage import SyncJobStage
from app.services.stage_events import RUN, start_run

FLAG = "AIOL_EMIT_STAGE_EVENTS"


def _organization(client: TestClient, register_org) -> uuid.UUID:
    response = client.get("/api/v1/organizations/me", headers=register_org()["headers"])
    assert response.status_code == 200, response.text
    return uuid.UUID(response.json()["id"])


def _job(db, org: uuid.UUID) -> SyncJob:
    job = SyncJob(
        organization_id=org,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.RUNNING,
        payload={},
    )
    db.add(job)
    db.flush()
    return job


def _stages(db, job_id: uuid.UUID) -> list[SyncJobStage]:
    db.expire_all()
    return list(
        db.execute(
            select(SyncJobStage).where(SyncJobStage.sync_job_id == job_id)
        ).scalars().all()
    )


@pytest.mark.parametrize("flag_value", [None, "false", "0", "no"])
def test_start_run_disabled_returns_without_writing_stage_rows(
    client: TestClient, register_org, db_session, monkeypatch, flag_value
) -> None:
    if flag_value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag_value)

    org_id = _organization(client, register_org)
    job = _job(db_session, org_id)

    assert start_run(db_session, job_id=job.id, organization_id=org_id) is None
    db_session.flush()

    assert _stages(db_session, job.id) == []


def test_start_run_enabled_writes_active_run_stages(
    client: TestClient, register_org, db_session, monkeypatch
) -> None:
    monkeypatch.setenv(FLAG, "true")

    org_id = _organization(client, register_org)
    job = _job(db_session, org_id)

    assert start_run(db_session, job_id=job.id, organization_id=org_id) is None
    db_session.flush()

    stages = _stages(db_session, job.id)
    assert {stage.stage_key for stage in stages} == set(RUN)
    assert len(stages) == len(RUN)
    assert all(stage.organization_id == org_id for stage in stages)
    assert all(stage.sync_job_id == job.id for stage in stages)
    assert all(stage.state == SyncJobStageState.ACTIVE for stage in stages)
    assert all(stage.started_at is not None for stage in stages)
    assert len({stage.started_at for stage in stages}) == 1
    assert all(stage.completed_at is None for stage in stages)
    assert all(stage.detail is None for stage in stages)
