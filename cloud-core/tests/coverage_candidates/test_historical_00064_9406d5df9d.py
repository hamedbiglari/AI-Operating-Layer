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


def test_bulk_segments_use_current_conversion_and_fall_back_per_document(db_session, job_inputs):
    args, make_document = job_inputs
    canonical = make_document('Canonical')
    legacy = make_document('Legacy', 'Stored legacy text.')
    empty_conversion = make_document('Empty conversion', 'Stored text pending conversion.')
    obsolete = _conversion(db_session, canonical, current=False)
    _element(db_session, obsolete, 0, 'Superseded text')
    current = _conversion(db_session, canonical)
    later = _element(db_session, current, 20, 'Raw second passage', normalized='Alternate wording')
    earlier = _element(db_session, current, 10, None, normalized='Normalized first passage')
    empty = _conversion(db_session, empty_conversion)

    result = service._segments_for_documents(
        db_session, documents=[legacy, canonical, empty_conversion], organization_id=args['organization_id'],
    )
    assert set(result) == {legacy.id, canonical.id, empty_conversion.id}
    segments, conversion_id, output_hash = result[canonical.id]
    assert (conversion_id, output_hash) == (current.id, current.output_hash)
    assert segments == [
        {'document_element_id': str(row.id), 'page': 2, 'element_type': 'paragraph', 'method': 'native',
         'extraction_confidence': 0.75, 'fragment_index': 0, 'text': text}
        for row, text in [(earlier, 'Normalized first passage'), (later, 'Raw second passage')]
    ]
    for document, provenance in [(legacy, (None, None)), (empty_conversion, (empty.id, empty.output_hash))]:
        assert result[document.id] == ([{
            'document_element_id': None, 'page': None, 'element_type': 'document_text',
            'method': 'stored_document_text', 'extraction_confidence': None,
            'fragment_index': 0, 'text': document.content,
        }], *provenance)
    assert service._segments_for_documents(db_session, documents=[], organization_id=args['organization_id']) == {}


@pytest.mark.parametrize('bulk', [False, True], ids=['single', 'update'])
@pytest.mark.parametrize('case', ['missing', 'unowned', 'blank', 'oversized'])
def test_rejected_input_creates_no_job(db_session, job_inputs, bulk, case):
    args, make_document = job_inputs
    document = make_document('Rejected input')
    document_id = document.id
    if case == 'missing':
        document_id = uuid4()
        status, detail = 404, 'One or more documents were not found' if bulk else 'Document not found'
    elif case == 'unowned':
        db_session.get(Source, document.source_id).owner_user_id = None
        status, detail = 404, 'One or more documents were not found' if bulk else 'Document source not found'
    elif case == 'blank':
        document.content = ' \n\t '
        status = 409
        detail = 'Every selected document must have extracted text' if bulk else 'Document has no stored text to extract claims from'
    else:
        # JSON escaping expands this short stored excerpt beyond the prompt budget.
        document.content = '\x01' * 1800
        status, detail = 422, 'An extraction item exceeds the safe input budget'
    db_session.flush()
    before = _job_ids(db_session, args)

    def create():
        if bulk:
            return service.create_knowledge_update_job(db_session, document_ids=[document_id], **args)
        return service.create_document_extraction_job(db_session, document_id=document_id, **args)

    _reject(create, status, detail)
    assert _job_ids(db_session, args) == before


@pytest.mark.parametrize('case', ['empty', 'duplicate', 'over_limit'])
def test_update_rejects_invalid_selection(db_session, job_inputs, case):
    args, _ = job_inputs
    document_id = uuid4()
    ids, detail = {
        'empty': ([], 'Select between 1 and 50000 documents'),
        'duplicate': ([document_id, document_id], 'A document may be selected only once'),
        'over_limit': ([document_id] * 50001, 'Select between 1 and 50000 documents'),
    }[case]
    before = _job_ids(db_session, args)
    _reject(lambda: service.create_knowledge_update_job(db_session, document_ids=ids, **args), 422, detail)
    assert _job_ids(db_session, args) == before


@pytest.mark.parametrize('bulk', [False, True], ids=['single', 'update'])
def test_batches_preserve_provenance_and_replay_until_document_completion(db_session, job_inputs, bulk):
    args, make_document = job_inputs
    document = make_document('Monitoring report')
    conversion = _conversion(db_session, document)
    elements = [
        _element(db_session, conversion, index, f'Passage {index}: ' + 'sample ' * 340)
        for index in range(4)
    ]
    companion = make_document('Independent report') if bulk else None
    ids = [document.id, companion.id] if bulk else [document.id]

    def create(selection):
        if bulk:
            return service.create_knowledge_update_job(db_session, document_ids=selection, **args)
        return service.create_document_extraction_job(db_session, document_id=selection[0], **args)

    job, created, count = create(ids)
    assert created is True
    assert (job.status, job.stage, job.output_contract) == ('queued', 'claim_extraction', 'ktp_v1')
    assert (job.created_by_user_id, job.knowledge_object_id, job.policy_id) == (
        args['user_id'], args['knowledge_object_id'], args['policy_id'],
    )
    assert job.max_output_tokens == 900
    items = _items(db_session, job)
    assert len(items) == count
    assert [item.position for item in items] == list(range(count))
    report_items = [item for item in items if item.document_id == document.id]
    assert len(report_items) > 1
    assert len({item.input_fingerprint for item in report_items}) == 1
    assert report_items[0].input_fingerprint
    assert [item.document_id for item in items] == sorted((item.document_id for item in items), key=str)
    prefix = f'doc-{document.id.hex}-' if bulk else ''
    assert [item.item_key for item in report_items] == [
        f'{prefix}source-{index:04d}' for index in range(1, len(report_items) + 1)
    ]
    excerpts = []
    for item in report_items:
        envelope = _envelope(item)
        assert item.source_id == document.source_id
        assert item.depends_on == []
        assert envelope['task_key'] == job.job_key
        assert envelope['document_id'] == str(document.id)
        assert envelope['source_id'] == str(document.source_id)
        excerpts.extend(envelope['source_excerpts'])
    assert [(excerpt['document_element_id'], excerpt['text']) for excerpt in excerpts] == [
        (str(element.id), element.text) for element in elements
    ]
    if bulk:
        companion_items = [item for item in items if item.document_id == companion.id]
        assert len(companion_items) == 1
        assert _envelope(companion_items[0])['source_excerpts'][0]['text'] == companion.content

    replay, created, replay_count = create(list(reversed(ids)))
    assert (replay.id, created, replay_count) == (job.id, False, count)
    assert [item.id for item in _items(db_session, replay)] == [item.id for item in items]

    job.status = 'completed_with_failures'
    for item in report_items[:-1]:
        item.status = 'completed'
    report_items[-1].status = 'failed'
    db_session.flush()
    replay, created, _ = create(ids)
    assert (replay.id, created) == (job.id, False)

    report_items[-1].status = 'completed'
    db_session.flush()
    detail = (
        'One or more selected documents are unchanged and already processed for this knowledge.'
        if bulk else 'This unchanged document has already been processed for this knowledge.'
    )
    before = _job_ids(db_session, args)
    _reject(lambda: create(ids), 409, detail)
    assert _job_ids(db_session, args) == before

    conversion.output_hash = 'd' * 64
    db_session.flush()
    revised, created, revised_count = create(ids)
    assert created is True
    assert revised.id != job.id
    assert revised_count == count
    revised_report = [item for item in _items(db_session, revised) if item.document_id == document.id]
    assert len(revised_report) == len(report_items)
    assert all(item.input_fingerprint != report_items[0].input_fingerprint for item in revised_report)
