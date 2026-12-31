"""Regression tests for the platform support document upload endpoint."""

from hashlib import sha256
from uuid import UUID

import pytest
from sqlalchemy import select

from app.api.v1 import admin as admin_api
from app.ingestion import storage as source_storage
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.platform_admin import PlatformAdmin
from app.models.sync_job import SyncJob
from app.security import rate_limit
from app.services import ingestion_job_service


ORIGINAL = b"Support upload regression evidence.\n"


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Use the limiter's Redis-unavailable path during account setup."""
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: None)


@pytest.fixture
def support_upload(client, db_session, register_org, monkeypatch, tmp_path):
    owner = register_org()
    operator = register_org()
    owner_id = UUID(owner["user"]["id"])
    organization_id = UUID(owner["organization"]["id"])
    operator_id = UUID(operator["user"]["id"])
    db_session.add(PlatformAdmin(
        user_id=operator_id,
        organization_id=UUID(operator["organization"]["id"]),
    ))
    db_session.flush()

    store = source_storage.OriginalSourceStore(root=tmp_path / "originals")
    monkeypatch.setattr(source_storage, "_store", store)
    root = f"/api/v1/admin/support/users/{owner_id}/sources"
    headers = operator["headers"]
    source = client.post(
        root,
        headers=headers,
        json={
            "source_type": "website",
            "title": "Support regression source",
            "url": "https://docs.example.org/source",
        },
    )
    assert source.status_code == 201, source.text
    source_id = UUID(source.json()["id"])
    return root, headers, owner_id, organization_id, operator_id, source_id


def test_invalid_ocr_languages_leave_no_upload_side_effects(
    client, db_session, support_upload, monkeypatch, tmp_path,
):
    root, headers, owner_id, organization_id, _, source_id = support_upload
    dispatched = []
    monkeypatch.setattr(admin_api.ingest_document_job, "delay", dispatched.append)

    response = client.post(
        f"{root}/{source_id}/upload",
        headers=headers,
        data={"ocr_languages": "eng;invalid", "enable_ocr": "false"},
        files={"file": ("evidence.txt", ORIGINAL, "text/plain")},
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"] == {
        "code": "VALIDATION_ERROR",
        "message": "OCR languages must be tesseract codes such as 'eng' or 'eng+fas'",
    }
    assert db_session.scalars(select(Document.id).where(Document.source_id == source_id)).all() == []
    assert db_session.scalars(select(SyncJob.id).where(
        SyncJob.organization_id == organization_id,
        SyncJob.owner_user_id == owner_id,
        SyncJob.job_type == SyncJobType.DOCUMENT_INGESTION,
    )).all() == []
    assert db_session.scalars(select(AuditLog.id).where(
        AuditLog.organization_id == organization_id,
        AuditLog.resource_id == owner_id,
        AuditLog.action == "support_access.document_uploaded",
    )).all() == []
    assert not any(path.is_file() for path in (tmp_path / "originals").rglob("*"))
    assert dispatched == []


@pytest.mark.parametrize("dispatch_mode", ["accepted", "broker_failure", "existing_job"])
def test_support_upload_retains_original_and_returns_durable_job(
    client, db_session, support_upload, monkeypatch, caplog, dispatch_mode,
):
    root, headers, owner_id, organization_id, operator_id, source_id = support_upload
    dispatched = []
    existing_ids = []

    def enqueue(job_id):
        dispatched.append(job_id)
        if dispatch_mode == "broker_failure":
            raise ConnectionError("test broker unavailable")

    monkeypatch.setattr(admin_api.ingest_document_job, "delay", enqueue)

    if dispatch_mode == "existing_job":
        create_job = ingestion_job_service.create_ingestion_job

        def create_then_replay(db, **kwargs):
            # Simulate another creator winning after this request has allocated its document ID.
            first_job, first_created = create_job(db, **kwargs)
            assert first_created is True
            existing_ids.append(first_job.id)
            return create_job(db, **kwargs)

        monkeypatch.setattr(ingestion_job_service, "create_ingestion_job", create_then_replay)

    with caplog.at_level("WARNING", logger=admin_api.__name__):
        response = client.post(
            f"{root}/{source_id}/upload",
            headers=headers,
            data={
                "title": "Stored evidence",
                "language": "en",
                "ocr_languages": " eng+fas ",
                "enable_ocr": "false",
            },
            files={"file": ("evidence.txt", ORIGINAL, "text/plain")},
        )

    assert response.status_code == 202, response.text
    body = response.json()
    job_id = UUID(body["job_id"])
    document_id = UUID(body["document_id"])
    conversion_id = UUID(body["conversion_id"])
    digest = sha256(ORIGINAL).hexdigest()
    assert body["job_created"] is (dispatch_mode != "existing_job")
    assert body["status"] == "queued"
    assert body["job_type"] == "document_ingestion"
    assert body["source_hash"] == digest
    assert body["storage_path_recorded"] is True
    assert body["status_url"] == f"/api/v1/documents/ingestion-jobs/{job_id}"

    db_session.expire_all()
    job = db_session.scalars(select(SyncJob).where(
        SyncJob.document_id == document_id,
        SyncJob.job_type == SyncJobType.DOCUMENT_INGESTION,
    )).one()
    assert job.id == job_id
    assert job.organization_id == organization_id
    assert job.owner_user_id == owner_id
    assert job.status == SyncJobStatus.QUEUED
    assert job.payload["source_id"] == str(source_id)
    assert job.payload["conversion_id"] == str(conversion_id)
    assert job.payload["source_hash"] == digest
    assert job.payload["ocr_languages"] == "eng+fas"
    assert job.payload["enable_ocr"] is False

    document = db_session.get(Document, document_id)
    assert document is not None
    assert document.source_id == source_id
    assert document.organization_id == organization_id
    assert document.title == "Stored evidence"
    conversion = db_session.get(DocumentConversion, conversion_id)
    assert conversion is not None
    assert conversion.document_id == document_id
    assert conversion.source_hash == digest
    assert conversion.original_filename == "evidence.txt"

    audit = db_session.scalars(select(AuditLog).where(
        AuditLog.organization_id == organization_id,
        AuditLog.resource_id == owner_id,
        AuditLog.action == "support_access.document_uploaded",
    )).one()
    assert audit.user_id == operator_id
    assert audit.new_value["target_resource_id"] == str(document_id)
    assert audit.new_value["source_id"] == str(source_id)

    original = client.get(
        f"{root}/{source_id}/documents/{document_id}/original", headers=headers,
    )
    assert original.status_code == 200, original.text
    assert original.content == ORIGINAL

    if dispatch_mode == "existing_job":
        assert existing_ids == [job_id]
        assert dispatched == []
    else:
        assert dispatched == [str(job_id)]

    if dispatch_mode == "broker_failure":
        assert any(
            f"support document ingestion enqueue failed for job {job_id}" in record.getMessage()
            and "test broker unavailable" in record.getMessage()
            for record in caplog.records
        )
