from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models.audit_log import AuditLog
from app.models.enums import SyncJobStatus, SyncJobType, UserRole, UserStatus
from app.models.organization import Organization
from app.models.sync_job import SyncJob
from app.models.user import User
from app.services.ingestion_job_service import (
    RetryNotEligible,
    create_ingestion_job,
    retry_job,
)


@pytest.fixture
def ingestion_job(db_session):
    organization = Organization(name="Retry regression", slug=f"retry-{uuid4().hex}")
    db_session.add(organization)
    db_session.flush()

    owner = User(
        organization_id=organization.id,
        email=f"owner-{uuid4().hex}@example.invalid",
        name="Job owner",
        role=UserRole.OWNER,
        status=UserStatus.ACTIVE,
    )
    administrator = User(
        organization_id=organization.id,
        email=f"admin-{uuid4().hex}@example.invalid",
        name="Retry administrator",
        role=UserRole.OWNER,
        status=UserStatus.ACTIVE,
    )
    db_session.add_all([owner, administrator])
    db_session.flush()

    job = SyncJob(
        organization_id=organization.id,
        owner_user_id=owner.id,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.FAILED,
        attempts=3,
        error_message="Original conversion failure",
        started_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        completed_at=datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc),
        idempotency_key=f"ingest:{uuid4().hex}",
        payload={"enable_ocr": False},
    )
    db_session.add(job)
    db_session.commit()
    return job, administrator.id


def _retry_audits(db_session, job_id):
    return db_session.scalars(
        select(AuditLog).where(
            AuditLog.resource_id == job_id,
            AuditLog.action == "ingestion_job.manual_retry",
        )
    ).all()


def test_create_requires_owner_without_inserting_job(db_session):
    organization_id = uuid4()
    with pytest.raises(ValueError, match="An owner user is required for document ingestion"):
        create_ingestion_job(
            db_session,
            organization_id=organization_id,
            site_id=None,
            source_id=uuid4(),
            document_id=uuid4(),
            conversion_id=uuid4(),
            source_hash="owner-required-regression",
            actor_user_id=None,
        )

    assert db_session.scalar(
        select(func.count()).select_from(SyncJob).where(
            SyncJob.organization_id == organization_id
        )
    ) == 0


@pytest.mark.parametrize("case", ["missing", "wrong_owner", "wrong_organization"])
def test_retry_returns_no_job_outside_lookup_scope(db_session, ingestion_job, case):
    job, administrator_id = ingestion_job
    result = retry_job(
        db_session,
        job_id=uuid4() if case == "missing" else job.id,
        organization_id=uuid4() if case == "wrong_organization" else job.organization_id,
        actor_user_id=administrator_id if case == "wrong_owner" else job.owner_user_id,
        can_access_all=case == "wrong_organization",
    )

    assert result == (None, False)
    db_session.refresh(job)
    assert job.status is SyncJobStatus.FAILED
    assert job.attempts == 3
    assert _retry_audits(db_session, job.id) == []


@pytest.mark.parametrize(
    "status",
    [
        SyncJobStatus.QUEUED,
        SyncJobStatus.RUNNING,
        SyncJobStatus.RETRYING,
        SyncJobStatus.SUCCEEDED,
        SyncJobStatus.CANCELLED,
    ],
)
def test_retry_rejects_ineligible_status(db_session, ingestion_job, status):
    job, _ = ingestion_job
    job.status = status
    db_session.commit()

    with pytest.raises(RetryNotEligible) as error:
        retry_job(
            db_session,
            job_id=job.id,
            organization_id=job.organization_id,
            actor_user_id=job.owner_user_id,
        )

    assert error.value.current_status is status
    db_session.refresh(job)
    assert job.status is status
    assert _retry_audits(db_session, job.id) == []


@pytest.mark.parametrize(
    ("status", "admin_scope"),
    [(SyncJobStatus.FAILED, False), (SyncJobStatus.DEAD_LETTER, True)],
)
def test_retry_requeues_same_job_and_records_audit(
    db_session, ingestion_job, status, admin_scope
):
    # Preserve the delegated-admin service behavior introduced with 6b31105.
    # Ordinary document endpoints must pass can_access_all=False and are
    # covered separately by the owner-only route regression.
    job, administrator_id = ingestion_job
    job.status = status
    db_session.commit()
    job_id = job.id
    organization_id = job.organization_id
    owner_id = job.owner_user_id
    idempotency_key = job.idempotency_key
    actor_id = administrator_id if admin_scope else owner_id
    retry_args = {
        "job_id": job_id,
        "organization_id": organization_id,
        "actor_user_id": actor_id,
        "can_access_all": admin_scope,
    }

    retried, dispatched = retry_job(db_session, **retry_args)

    assert dispatched is True
    assert retried.id == job_id
    db_session.expire_all()
    persisted = db_session.scalars(
        select(SyncJob).where(SyncJob.organization_id == organization_id)
    ).one()
    assert persisted.id == job_id
    assert persisted.owner_user_id == owner_id
    assert persisted.status is SyncJobStatus.QUEUED
    assert persisted.attempts == 3
    assert persisted.started_at is None
    assert persisted.completed_at is None
    assert persisted.error_message == "Original conversion failure"
    assert persisted.idempotency_key == idempotency_key
    assert persisted.payload == {"enable_ocr": False}

    with pytest.raises(RetryNotEligible) as repeated:
        retry_job(db_session, **retry_args)
    assert repeated.value.current_status is SyncJobStatus.QUEUED

    audit, = _retry_audits(db_session, job_id)
    assert audit.organization_id == organization_id
    assert audit.user_id == actor_id
    assert audit.resource_type == "sync_job"
    assert audit.new_value == {"attempts_before_retry": 3}
