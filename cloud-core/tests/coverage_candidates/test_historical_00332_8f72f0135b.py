from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.sync_job import SyncJob
from app.services.ingestion_job_service import create_ingestion_job


@pytest.fixture
def ingestion_request(client, register_org, db_session):
    org = register_org()
    headers = org['headers']
    source_response = client.post(
        '/api/v1/sources',
        json={'source_type': 'website', 'title': 'Ingestion regression source'},
        headers=headers,
    )
    assert source_response.status_code in (200, 201), source_response.text
    source_id = source_response.json()['id']
    document_response = client.post(
        '/api/v1/documents',
        params={'source_id': source_id},
        json={'title': 'Ingestion regression document', 'content': 'Fixture content'},
        headers=headers,
    )
    assert document_response.status_code in (200, 201), document_response.text
    document = db_session.get(Document, UUID(document_response.json()['id']))
    assert document is not None
    return {
        'organization_id': document.organization_id,
        'site_id': None,
        'source_id': document.source_id,
        'document_id': document.id,
        'conversion_id': uuid4(),
        'source_hash': 'a' * 64,
        'actor_user_id': UUID(org['user']['id']),
    }


def _job_ids(db_session, organization_id):
    return set(db_session.scalars(select(SyncJob.id).where(
        SyncJob.organization_id == organization_id,
    )))


def _queue_audit_ids(db_session, organization_id):
    return set(db_session.scalars(select(AuditLog.id).where(
        AuditLog.organization_id == organization_id,
        AuditLog.action == 'document_ingestion.queued',
    )))


def test_create_requires_owner_without_inserting_job(db_session, ingestion_request):
    organization_id = ingestion_request['organization_id']
    jobs_before = _job_ids(db_session, organization_id)
    audits_before = _queue_audit_ids(db_session, organization_id)
    request_without_owner = dict(ingestion_request, actor_user_id=None, owner_user_id=None)

    with pytest.raises(ValueError, match=r'^An owner user is required for document ingestion\.$'):
        create_ingestion_job(db_session, **request_without_owner)

    assert _job_ids(db_session, organization_id) == jobs_before
    assert _queue_audit_ids(db_session, organization_id) == audits_before


def test_create_returns_existing_job_without_duplicate_rows(db_session, ingestion_request):
    organization_id = ingestion_request['organization_id']
    jobs_before = _job_ids(db_session, organization_id)
    audits_before = _queue_audit_ids(db_session, organization_id)

    first, created = create_ingestion_job(db_session, **ingestion_request)

    assert created is True
    assert first.job_type == SyncJobType.DOCUMENT_INGESTION
    assert first.status == SyncJobStatus.QUEUED
    assert first.owner_user_id == ingestion_request['actor_user_id']
    assert first.document_id == ingestion_request['document_id']
    assert first.payload['conversion_id'] == str(ingestion_request['conversion_id'])
    assert _job_ids(db_session, organization_id) == jobs_before | {first.id}
    audit_ids_after_create = _queue_audit_ids(db_session, organization_id)
    assert audits_before < audit_ids_after_create
    assert len(audit_ids_after_create - audits_before) == 1
    audit = db_session.get(AuditLog, (audit_ids_after_create - audits_before).pop())
    assert audit.resource_id == first.id

    retry = dict(ingestion_request, conversion_id=uuid4(), ocr_languages='fra', enable_ocr=False)
    existing, created = create_ingestion_job(db_session, **retry)

    assert created is False
    assert existing.id == first.id
    db_session.refresh(existing)
    assert existing.payload['conversion_id'] == str(ingestion_request['conversion_id'])
    assert existing.payload['ocr_languages'] == 'eng'
    assert existing.payload['enable_ocr'] is True
    assert _job_ids(db_session, organization_id) == jobs_before | {first.id}
    assert _queue_audit_ids(db_session, organization_id) == audit_ids_after_create
