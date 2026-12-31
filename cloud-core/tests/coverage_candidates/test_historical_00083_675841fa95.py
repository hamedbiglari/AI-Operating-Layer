"""Database contracts for source segmentation and KTP job creation."""

import json
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.source import Source
from app.models.user import User
from app.services import knowledge_transfer_job_service as service


@pytest.fixture
def job_inputs(client, db_session, register_org):
    account = register_org()
    user = db_session.get(User, UUID(account['user']['id']))

    def post(path, **payload):
        response = client.post(path, headers=account['headers'], json=payload)
        assert response.status_code == 201, response.text
        return UUID(response.json()['id'])

    topic_id = post('/api/v1/knowledge', canonical_name='Reservoir monitoring', object_type='topic')
    policy = AIRoutingPolicy(organization_id=user.organization_id, name='Extraction policy', mode='manual_single')
    db_session.add(policy)
    db_session.flush()

    def make_document(title, content='The reservoir measured 14 mg/L.'):
        source_id = post('/api/v1/sources', source_type='scientific_paper', title=title)
        document_id = post(f'/api/v1/documents?source_id={source_id}', title=f'{title} full text', content=content)
        return db_session.get(Document, document_id)

    return {
        'organization_id': user.organization_id,
        'user_id': user.id,
        'knowledge_object_id': topic_id,
        'policy_id': policy.id,
    }, make_document


def _conversion(db, document, *, current=True):
    row = DocumentConversion(
        organization_id=document.organization_id, document_id=document.id,
        original_filename='report.pdf', source_hash='a' * 64, source_size_bytes=100,
        converter_name='fixture', converter_version='1', output_hash=('b' if current else 'c') * 64,
        is_current=current,
    )
    db.add(row)
    db.flush()
    return row


def _element(db, conversion, order, text, *, normalized=None):
    row = DocumentElement(
        organization_id=conversion.organization_id, document_id=conversion.document_id,
        conversion_id=conversion.id, reading_order=order, block_id=f'block-{order}',
        element_type='paragraph', page=2, method='native', confidence=0.75,
        text=text, normalized_text=normalized,
    )
    db.add(row)
    db.flush()
    return row


def _items(db, job):
    return db.scalars(select(AIJobItem).where(AIJobItem.job_id == job.id).order_by(AIJobItem.position)).all()


def _envelope(item):
    return json.loads(item.prompt.split('Untrusted source metadata and extraction data (JSON):\n', 1)[1])


def _job_ids(db, args):
    return set(db.scalars(select(AIJob.id).where(AIJob.organization_id == args['organization_id'])))


def _reject(call, status, detail):
    with pytest.raises(HTTPException) as error:
        call()
    assert (error.value.status_code, error.value.detail) == (status, detail)










def test_update_rejects_empty_segment_result_without_queuing_a_job(db_session, job_inputs, monkeypatch):
    args, make_document = job_inputs
    documents = sorted(
        [make_document('Chemistry report'), make_document('Water level report')],
        key=lambda document: str(document.id),
    )
    missing_segments = documents[1]
    real_segment_loader = service._segments_for_documents

    def load_segments(db, *, documents, organization_id):
        result = real_segment_loader(db, documents=documents, organization_id=organization_id)
        excerpts, conversion_id, output_hash = result[missing_segments.id]
        assert excerpts
        result[missing_segments.id] = ([], conversion_id, output_hash)
        return result

    monkeypatch.setattr(service, '_segments_for_documents', load_segments)
    before = _job_ids(db_session, args)
    _reject(
        lambda: service.create_knowledge_update_job(
            db_session, document_ids=[document.id for document in documents], **args,
        ),
        409,
        'Every selected document must have extracted text',
    )
    assert _job_ids(db_session, args) == before


def test_update_enforces_total_item_limit_across_documents(db_session, job_inputs, monkeypatch):
    args, make_document = job_inputs
    first = make_document('Chemistry report')
    second = make_document('Water level report')
    monkeypatch.setattr(service, '_MAX_ITEMS', 1)

    job, created, count = service.create_knowledge_update_job(db_session, document_ids=[first.id], **args)
    assert (created, count) == (True, 1)
    items = _items(db_session, job)
    assert [item.document_id for item in items] == [first.id]
    assert _envelope(items[0])['source_excerpts'][0]['text'] == first.content

    before = _job_ids(db_session, args)
    _reject(
        lambda: service.create_knowledge_update_job(db_session, document_ids=[first.id, second.id], **args),
        422,
        'Update requires more than 1 extraction items',
    )
    assert _job_ids(db_session, args) == before
    assert [item.id for item in _items(db_session, job)] == [items[0].id]
