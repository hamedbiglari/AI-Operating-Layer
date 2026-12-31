from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.enums import EvidenceStatus, EvidenceStrength
from app.models.evidence import Evidence
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.source import Source
from app.services import evidence_service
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
        db,
        organization_id=source.organization_id,
        user_id=source.owner_user_id,
        document_id=document_id,
        document_element_id=element_id,
    )




def test_element_location_rejects_document_after_source_loses_owner(db_session, records, elements):
    _, source, document_id = records
    element = elements(1, 'p1', element_type='paragraph', text='A finding')
    owner_id = source.owner_user_id
    assert locate(db_session, source, document_id, element.id)['block_id'] == 'p1'

    source.owner_user_id = None
    db_session.flush()

    with pytest.raises(HTTPException) as exc:
        _element_location(
            db_session,
            organization_id=source.organization_id,
            user_id=owner_id,
            document_id=document_id,
            document_element_id=element.id,
        )
    assert (exc.value.status_code, exc.value.detail) == (404, 'Document not found')


def test_element_location_rechecks_source_owner_after_document_lookup(
    db_session, records, elements, monkeypatch,
):
    _, source, document_id = records
    element = elements(1, 'p1', element_type='paragraph', text='A finding')
    assert locate(db_session, source, document_id, element.id)['source_id'] == str(source.id)
    execute = db_session.execute

    def remove_owner_after_document_lookup(statement, *args, **kwargs):
        result = execute(statement, *args, **kwargs)
        columns = getattr(statement, 'column_descriptions', ())
        if columns and columns[0].get('entity') is Document:
            source.owner_user_id = None
            db_session.flush()
        return result

    monkeypatch.setattr(db_session, 'execute', remove_owner_after_document_lookup)

    with pytest.raises(HTTPException) as exc:
        locate(db_session, source, document_id, element.id)

    assert (exc.value.status_code, exc.value.detail) == (404, 'Source not found')






def audit_entries(db, evidence, action):
    return list(db.scalars(select(AuditLog).where(
        AuditLog.resource_id == evidence.id, AuditLog.action == action,
    )))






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
