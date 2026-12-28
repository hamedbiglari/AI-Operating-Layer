from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.enums import EvidenceStatus, EvidenceStrength
from app.models.evidence import Evidence
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.source import Source
from app.services.evidence_service import (
    _element_location,
    _record_evidence_graph_change,
    list_evidence,
    review_evidence,
    update_evidence,
)
from app.services.knowledge_graph_version_service import snapshot_evidence


@pytest.fixture
def records(client, register_org, db_session):
    headers = register_org()['headers']

    def post(path, **body):
        response = client.post(f'/api/v1/{path}', headers=headers, json=body)
        assert response.status_code == 201, response.text
        return response.json()

    source_data = post('sources', source_type='scientific_paper', title='Trial report')
    source = db_session.get(Source, UUID(source_data['id']))
    document = post(f'documents?source_id={source.id}', title='Trial', content='Trial results.')
    return post, source, UUID(document['id'])


def make_evidence(db, post, source, **fields):
    body = post('evidence', source_id=str(source.id), summary='Original finding', **fields)
    return db.get(Evidence, UUID(body['id']))


@pytest.fixture
def elements(db_session, records):
    _, source, document_id = records
    conversion = DocumentConversion(
        organization_id=source.organization_id,
        document_id=document_id,
        original_filename='trial.pdf',
        source_hash='a' * 64,
        source_size_bytes=100,
        converter_name='test',
        converter_version='1',
        layout_provider='fixture-layout',
        layout_provider_version='2',
    )
    db_session.add(conversion)
    db_session.flush()

    def add(order, block_id, **fields):
        element = DocumentElement(
            organization_id=source.organization_id,
            document_id=document_id,
            conversion_id=conversion.id,
            reading_order=order,
            block_id=block_id,
            page=2,
            method='test',
            **fields,
        )
        db_session.add(element)
        db_session.flush()
        return element

    return add


def locate(db, source, document_id, element_id):
    return _element_location(
        db, organization_id=source.organization_id, user_id=source.owner_user_id,
        document_id=document_id, document_element_id=element_id,
    )








def audit_entries(db, evidence, action):
    return list(db.scalars(select(AuditLog).where(
        AuditLog.resource_id == evidence.id, AuditLog.action == action,
    )))






def test_list_evidence_filters_rows_and_total_by_document(db_session, records):
    post, source, document_id = records
    sibling = post(f'documents?source_id={source.id}', title='Sibling', content='Other text.')
    matching = make_evidence(db_session, post, source, document_id=str(document_id), study_type='cohort')
    make_evidence(db_session, post, source, document_id=sibling['id'], study_type='cohort')
    make_evidence(db_session, post, source, study_type='cohort')

    filters = dict(
        organization_id=source.organization_id,
        user_id=source.owner_user_id,
        source_id=source.id,
        document_id=document_id,
        study_type='cohort',
        status_filter=None,
    )
    rows, total = list_evidence(db_session, **filters, limit=10, offset=0)
    assert [(row.id, row.document_id) for row in rows] == [(matching.id, document_id)]
    assert total == 1
    assert list_evidence(db_session, **filters, limit=10, offset=1) == ([], 1)


@pytest.fixture
def linked_evidence(db_session, records):
    post, source, _ = records
    topic = post('knowledge', canonical_name='Trial plant', object_type='plant')
    subject = post('entities', knowledge_object_id=topic['id'], entity_type='plant', canonical_name='Trial plant')
    claim = post('claims', knowledge_object_id=topic['id'], subject_entity_id=subject['id'],
                 predicate='has_taste', object_value='sweet')
    evidence = make_evidence(db_session, post, source, evidence_strength='very_low')
    post('claim-evidence', claim_id=claim['id'], evidence_id=str(evidence.id), relation='supports')
    return source, evidence, UUID(topic['id']), claim['id']


def revisions(db, topic_id, summary):
    return list(db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.knowledge_object_id == topic_id,
        KnowledgeGraphVersion.change_summary == summary,
    )))
