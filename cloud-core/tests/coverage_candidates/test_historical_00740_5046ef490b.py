from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.enums import SyncJobStatus, SyncJobType
from app.models.organization import Organization
from app.models.sync_job import SyncJob
from app.services.ingestion_job_service import create_ingestion_job, succeed


@pytest.mark.parametrize(
    "result",
    [None, {}, {"conversion_status": "succeeded", "tables": 2}],
    ids=["no-result", "empty-result", "conversion-result"],
)
def test_succeed_persists_completion_and_preserves_job_payload(
    db_session: Session, result: dict | None
) -> None:
    organization = Organization(name="Ingestion regression", slug=f"ingestion-{uuid4().hex}")
    db_session.add(organization)
    db_session.flush()

    original_payload = {"source_hash": "test-source", "ocr_languages": "eng"}
    started_at = datetime(2025, 1, 1, tzinfo=timezone.utc)
    job = SyncJob(
        organization_id=organization.id,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.RUNNING,
        payload=original_payload.copy(),
        attempts=2,
        started_at=started_at,
        error_message="Previous conversion attempt failed",
    )
    db_session.add(job)
    db_session.flush()
    job_id = job.id

    before = datetime.now(timezone.utc)
    completed_job = succeed(db_session, job=job, result=result)
    after = datetime.now(timezone.utc)

    assert completed_job.id == job_id
    db_session.expunge(job)
    stored_job = db_session.get(SyncJob, job_id)
    assert stored_job is not None
    assert stored_job.status == SyncJobStatus.SUCCEEDED
    assert stored_job.completed_at is not None
    assert before <= stored_job.completed_at <= after
    assert stored_job.error_message is None
    assert stored_job.attempts == 2
    assert stored_job.started_at == started_at
    expected_payload = original_payload.copy()
    if result:
        expected_payload["result"] = result
    assert stored_job.payload == expected_payload


def test_create_requires_owner_without_inserting_job(db_session: Session) -> None:
    organization_id = uuid4()
    job_count = select(func.count()).select_from(SyncJob).where(
        SyncJob.organization_id == organization_id
    )
    assert db_session.execute(job_count).scalar_one() == 0

    with pytest.raises(ValueError, match="An owner user is required for document ingestion"):
        create_ingestion_job(
            db_session,
            organization_id=organization_id,
            site_id=None,
            source_id=uuid4(),
            document_id=uuid4(),
            conversion_id=uuid4(),
            source_hash="owner-required",
            actor_user_id=None,
            owner_user_id=None,
        )

    assert db_session.execute(job_count).scalar_one() == 0
