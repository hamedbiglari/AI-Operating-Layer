from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.api.v1.documents import _accepted_upload
from app.models.document_artifact import DocumentConversion
from app.models.enums import DocumentConversionStatus, SyncJobStatus, SyncJobType
from app.models.sync_job import SyncJob


@pytest.mark.parametrize(
    "conversion_reference",
    ["omitted", "missing", "foreign", "explicit"],
)
def test_accepted_upload_resolves_conversion_within_job_organization(
    client, register_org, db_session, conversion_reference
):
    def create_document():
        org = register_org()
        headers = org["headers"]
        source = client.post(
            "/api/v1/sources",
            json={"source_type": "website", "title": "Upload source"},
            headers=headers,
        )
        assert source.status_code == 201, source.text
        document = client.post(
            f"/api/v1/documents?source_id={source.json()['id']}",
            json={"title": "Uploaded document"},
            headers=headers,
        )
        assert document.status_code == 201, document.text
        return UUID(org["organization"]["id"]), UUID(document.json()["id"])

    organization_id, document_id = create_document()
    now = datetime.now(timezone.utc)
    source_hash = "a" * 64
    storage_path = "uploads/original.pdf"

    def add_conversion(org_id, doc_id, created_at, *, current, path):
        conversion = DocumentConversion(
            id=uuid4(),
            organization_id=org_id,
            document_id=doc_id,
            original_filename="original.pdf",
            source_hash=source_hash,
            source_size_bytes=12,
            storage_path=path,
            converter_name="test",
            converter_version="1",
            conversion_status=DocumentConversionStatus.PENDING,
            is_current=current,
            processing_state="queued",
            created_at=created_at,
        )
        db_session.add(conversion)
        return conversion.id

    newest_id = add_conversion(
        organization_id, document_id, now, current=True, path=storage_path
    )
    older_id = add_conversion(
        organization_id, document_id, now - timedelta(days=1), current=False, path=None
    )
    payload = {}
    if conversion_reference == "missing":
        payload["conversion_id"] = str(uuid4())
    elif conversion_reference == "foreign":
        foreign_org_id, foreign_doc_id = create_document()
        foreign_id = add_conversion(
            foreign_org_id, foreign_doc_id, now, current=True, path=None
        )
        payload["conversion_id"] = str(foreign_id)
    elif conversion_reference == "explicit":
        payload = {"document_id": str(document_id), "conversion_id": str(older_id)}

    job = SyncJob(
        id=uuid4(),
        organization_id=organization_id,
        document_id=None if conversion_reference == "explicit" else document_id,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.QUEUED,
        payload=payload,
        created_at=now,
    )
    db_session.add(job)
    db_session.flush()

    created = conversion_reference == "explicit"
    accepted = _accepted_upload(db_session, job, source_hash=source_hash, created=created)

    assert accepted.document_id == document_id
    assert accepted.conversion_id == (older_id if created else newest_id)
    assert accepted.storage_path_recorded is (not created)
    assert accepted.job_id == job.id
    assert accepted.job_type == SyncJobType.DOCUMENT_INGESTION
    assert accepted.status == SyncJobStatus.QUEUED
    assert accepted.job_created is created
    assert accepted.source_hash == source_hash
    assert accepted.created_at == now
    assert accepted.status_url == f"/api/v1/documents/ingestion-jobs/{job.id}"
