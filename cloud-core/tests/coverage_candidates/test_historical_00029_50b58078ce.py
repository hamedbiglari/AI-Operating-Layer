import json
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.evidence import Evidence
from app.models.evidence_conflict import EvidenceConflict
from app.models.source import Source
from app.schemas.knowledge_transfer import KTPClaim, KTPEvidence
from app.services import knowledge_reconciliation_service as reconciliation


QUOTE = 'Toranjebin contains mannitol'


@pytest.fixture
def owner(register_org):
    return register_org()


@pytest.fixture
def citation(db_session, owner):
    source = Source(
        organization_id=UUID(owner['organization']['id']),
        owner_user_id=UUID(owner['user']['id']),
        source_type='scientific_paper',
        title='Exudate analysis',
        abstract=f'Abstract: {QUOTE}.',
    )
    db_session.add(source)
    db_session.flush()
    document = Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title='Analysis results',
        content=f'Results: {QUOTE}.',
    )
    db_session.add(document)
    db_session.flush()
    return source, document


@pytest.fixture
def make_element(db_session, citation):
    _, document = citation

    def create(*, text, normalized_text=None, element_type='paragraph', attributes=None):
        conversion = DocumentConversion(
            organization_id=document.organization_id,
            document_id=document.id,
            original_filename='analysis.pdf',
            source_hash='a' * 64,
            source_size_bytes=100,
            converter_name='test',
            converter_version='1',
        )
        db_session.add(conversion)
        db_session.flush()
        element = DocumentElement(
            organization_id=document.organization_id,
            document_id=document.id,
            conversion_id=conversion.id,
            element_type=element_type,
            reading_order=1,
            page=2,
            block_id='results',
            text=text,
            normalized_text=normalized_text,
            attributes=attributes or {},
            method='test',
        )
        db_session.add(element)
        db_session.flush()
        return element

    return create


def check(db, source, document, **overrides):
    evidence = KTPEvidence.model_validate({
        'source_id': source.id,
        'document_id': document.id if document is not None else None,
        'quote': QUOTE,
        **overrides,
    })
    claim = KTPClaim(
        local_id='composition', subject='Toranjebin', predicate='contains',
        object_value='mannitol', evidence=[evidence],
    )
    return reconciliation._check_evidence(
        db, source.organization_id, claim, evidence,
        {'toranjebin', 'taranjabin'}, source.owner_user_id,
    )


@pytest.mark.parametrize(
    ('overrides', 'expected'),
    [
        ({'route': 'unrecognized'}, ('UNKNOWN_ROUTE', {'route': 'unrecognized'})),
        ({'route': 'compound_human'}, ('INDIRECT_ROUTE_MARKED_DIRECT', {'route': 'compound_human'})),
        ({'about': 'Mannitol'}, ('EVIDENCE_ABOUT_OTHER_ENTITY_MARKED_DIRECT', {'about': 'Mannitol'})),
    ],
    ids=['unknown-route', 'indirect-route-as-direct', 'other-subject-as-direct'],
)
def test_rejects_mislabeled_evidence(db_session, citation, overrides, expected):
    assert check(db_session, *citation, **overrides) == expected


@pytest.mark.parametrize(
    'labels',
    [
        {'route': 'direct_subject', 'about': '  TARANJABIN  '},
        {'route': 'compound_human', 'directness': 'indirect', 'about': 'Mannitol'},
    ],
    ids=['normalized-subject-alias', 'indirect-compound-evidence'],
)
def test_accepts_consistently_labeled_evidence(db_session, citation, labels):
    _, document = citation
    code, facts = check(db_session, *citation, **labels)
    assert code is None
    assert facts['document_id'] == document.id
    assert facts['basis'] == 'partial_text'


def test_provenance_rejects_a_source_outside_the_owner_scope(db_session, citation):
    source, document = citation
    evidence = KTPEvidence(source_id=source.id, document_id=document.id, quote=QUOTE)
    claim = KTPClaim(local_id='composition', subject='Toranjebin', predicate='contains', evidence=[evidence])
    assert reconciliation._check_evidence(
        db_session, source.organization_id, claim, evidence, {'toranjebin'}, uuid4(),
    ) == ('SOURCE_REFERENCE_INVALID', {'detail': 'Source not found'})


def test_provenance_rejects_missing_element(db_session, citation):
    assert check(db_session, *citation, document_element_id=uuid4()) == (
        'SOURCE_REFERENCE_INVALID', {'detail': 'Document element not found'},
    )


def test_rejects_element_that_disappears_after_location_lookup(
    db_session, citation, make_element, monkeypatch,
):
    element = make_element(text=QUOTE)
    element_id = element.id
    original_location = reconciliation._element_location

    def remove_after_location(db, **kwargs):
        location = original_location(db, **kwargs)
        assert location['page'] == 2
        db.delete(element)
        db.flush()
        return location

    monkeypatch.setattr(reconciliation, '_element_location', remove_after_location)
    assert check(db_session, *citation, document_element_id=element_id) == (
        'SOURCE_REFERENCE_INVALID', {'document_element_id': str(element_id)},
    )


def test_rejects_source_that_disappears_after_provenance_validation(db_session, owner, monkeypatch):
    source = Source(
        organization_id=UUID(owner['organization']['id']),
        owner_user_id=UUID(owner['user']['id']),
        source_type='scientific_paper',
        title='Standalone abstract',
        abstract=QUOTE,
    )
    db_session.add(source)
    db_session.flush()
    original_validate = reconciliation._validate_provenance_chain

    def remove_after_validation(db, **kwargs):
        original_validate(db, **kwargs)
        db.delete(source)
        db.flush()

    monkeypatch.setattr(reconciliation, '_validate_provenance_chain', remove_after_validation)
    assert check(db_session, source, None) == (
        'SOURCE_REFERENCE_INVALID', {'detail': 'The source does not belong to this knowledge owner'},
    )


def test_element_page_must_match_citation_page(db_session, citation, make_element):
    element = make_element(text=QUOTE)
    assert check(db_session, *citation, document_element_id=element.id, page=3) == (
        'PAGE_LOCATION_MISMATCH', {'provided_page': 3, 'element_page': 2},
    )


def test_quote_in_document_must_also_be_in_cited_element(db_session, citation, make_element):
    element = make_element(text='The sample was stored at room temperature.')
    assert check(db_session, *citation, document_element_id=element.id, page=2) == (
        'CITATION_LOCATION_MISMATCH', {'document_element_id': str(element.id)},
    )


def test_raw_element_text_takes_precedence_when_both_fields_match(db_session, citation, make_element):
    element = make_element(text=f'Raw: {QUOTE}', normalized_text=f'Normalized entry: {QUOTE}')
    code, facts = check(db_session, *citation, document_element_id=element.id)
    assert code is None
    assert facts['location']['element_text_span'] == {
        'field': 'text', 'coordinate_unit': 'unicode_code_point',
        'start_char': len('Raw: '), 'end_char': len('Raw: ') + len(QUOTE),
        'match_mode': 'exact',
    }


def test_abstract_quote_keeps_unverified_page_and_source_offsets(db_session, citation):
    source, document = citation
    document.content = 'An unrelated methods excerpt.'
    code, facts = check(db_session, source, document, document_id=None, page=4)
    assert code is None
    assert facts['basis'] == 'abstract'
    assert facts['document_id'] is None
    location = facts['location']
    assert location['source_id'] == str(source.id)
    assert 'document_id' not in location
    assert location['provided_page'] == 4
    assert location['page_number_basis'] == 'user_supplied_without_verified_element_page'
    span = location['text_span']
    assert span == {
        'basis': 'abstract', 'document_id': None, 'page': None, 'provided_page': 4,
        'coordinate_unit': 'unicode_code_point', 'start_char': len('Abstract: '),
        'end_char': len('Abstract: ') + len(QUOTE), 'match_mode': 'exact',
    }
    assert source.abstract[span['start_char']:span['end_char']] == QUOTE


@pytest.mark.parametrize(
    ('abstract', 'expected'),
    [
        (None, ('SOURCE_TEXT_UNAVAILABLE', {})),
        ('Unrelated abstract.', ('CITATION_MISMATCH', {'searched': ['abstract']})),
    ],
    ids=['no-stored-text', 'quote-not-in-stored-text'],
)
def test_rejects_unverifiable_quote(db_session, citation, abstract, expected):
    source, document = citation
    source.abstract = abstract
    document.content = None
    assert check(db_session, source, document) == expected


@pytest.mark.parametrize(
    ('element_type', 'attributes', 'expected_cell'),
    [
        ('paragraph', {}, None),
        ('table', {'rows': [['Compound'], [QUOTE]]}, {'row': 1, 'column': 0, 'index_base': 0}),
        ('table', {'rows': [['Compound'], ['Sucrose']]}, None),
    ],
    ids=['paragraph', 'table-with-matching-cell', 'table-without-matching-cell'],
)
def test_records_span_in_normalized_element_text(
    db_session, citation, make_element, element_type, attributes, expected_cell,
):
    _, document = citation
    normalized_text = f'Entry: {QUOTE}.'
    element = make_element(
        text='Uncorrected extraction', normalized_text=normalized_text,
        element_type=element_type, attributes=attributes,
    )
    code, facts = check(db_session, *citation, document_element_id=element.id, page=2)
    assert code is None
    assert facts['document_id'] == document.id
    location = facts['location']
    assert location['page'] == 2
    assert 'provided_page' not in location
    document_span = location['text_span']
    assert document.content[document_span['start_char']:document_span['end_char']] == QUOTE
    expected_span = {
        'field': 'normalized_text', 'coordinate_unit': 'unicode_code_point',
        'start_char': len('Entry: '), 'end_char': len('Entry: ') + len(QUOTE),
        'match_mode': 'exact',
    }
    if expected_cell is not None:
        expected_span['cell'] = expected_cell
    assert location['element_text_span'] == expected_span


def test_retains_document_span_when_element_offsets_are_unavailable(db_session, citation, make_element):
    _, document = citation
    quote = '가나다라마바사아'
    document.content = f'Results: {quote}.'
    # Full-string NFC composes the initial Hangul Jamo pair. The element
    # offset mapper normalizes those two letters in separate clusters.
    element = make_element(text='\u1100\u1161나다라마바사아')
    code, facts = check(db_session, *citation, document_element_id=element.id, page=2, quote=quote)
    assert code is None
    location = facts['location']
    assert location['page'] == 2
    assert 'element_text_span' not in location
    span = location['text_span']
    assert span['match_mode'] == 'exact'
    assert document.content[span['start_char']:span['end_char']] == quote


def test_evidence_row_persists_draft_and_merges_provenance_without_overwriting_basis(db_session, citation):
    source, document = citation
    source.full_text_accessed = True
    source.full_text_origin = 'user_upload'
    source.full_text_document_id = document.id
    evidence = KTPEvidence(source_id=source.id, document_id=document.id, quote=QUOTE, confidence=1.0)
    code, facts = check(db_session, *citation, confidence=evidence.confidence)
    assert code is None
    assert facts['basis'] == 'full_text'
    row, created, _before = reconciliation._evidence_row(db_session, source.organization_id, evidence, facts, uuid4())
    assert created is True
    row_id = row.id
    db_session.refresh(row)
    assert row.document_id == document.id
    assert row.status.value == 'draft'
    assert row.source_generated is True and row.human_reviewed is False
    assert row.extraction_confidence == Decimal('0.990')
    assert row.basis == 'full_text'
    assert row.location == facts['location']

    document.content = 'An unrelated methods excerpt.'
    source.title = 'Revised source title'
    code, refreshed_facts = check(db_session, *citation, confidence=evidence.confidence)
    assert code is None
    assert refreshed_facts['basis'] == 'abstract'
    reused, created, _before = reconciliation._evidence_row(
        db_session, source.organization_id, evidence, refreshed_facts, uuid4(),
    )
    assert created is False
    assert reused.id == row_id
    db_session.flush()
    db_session.refresh(reused)
    assert reused.basis == 'full_text'
    assert reused.location == {**facts['location'], **refreshed_facts['location']}
    assert reused.location['source_title'] == 'Revised source title'
    assert reused.location['text_span']['basis'] == 'abstract'


def test_repeated_links_and_conflict_state(client, db_session, owner, citation):
    source, document = citation
    headers = owner['headers']
    topic_response = client.post('/api/v1/knowledge', headers=headers, json={
        'canonical_name': 'Toranjebin', 'object_type': 'plant',
    })
    assert topic_response.status_code == 201, topic_response.text
    topic_id = topic_response.json()['id']
    entity_response = client.post('/api/v1/entities', headers=headers, json={
        'knowledge_object_id': topic_id, 'entity_type': 'substance', 'canonical_name': 'Toranjebin',
    })
    assert entity_response.status_code == 201, entity_response.text

    contrary_quote = 'No mannitol was detected in the exudate'
    contrary_source = Source(
        organization_id=source.organization_id, owner_user_id=source.owner_user_id,
        source_type='scientific_paper', title='Independent analysis', abstract=contrary_quote,
    )
    db_session.add(contrary_source)
    db_session.flush()
    evidence = [
        {'source_id': str(source.id), 'document_id': str(document.id), 'quote': QUOTE},
        {'source_id': str(contrary_source.id), 'quote': contrary_quote, 'relation': 'contradicts'},
    ]

    def ingest(local_id):
        return reconciliation.ingest(
            db_session, organization_id=source.organization_id, knowledge_object_id=UUID(topic_id),
            actor_user_id=source.owner_user_id, submitted_by='worker',
            raw=json.dumps({'ktp_version': 1, 'claims': [{
                'local_id': local_id, 'subject': 'Toranjebin', 'predicate': 'contains',
                'object_value': 'mannitol', 'evidence': evidence,
            }]}),
        )

    first = ingest('first-worker')
    repeated = ingest('second-worker')
    assert first.status == repeated.status == 'reconciled'
    assert first.id != repeated.id
    first_outcome, = first.reconciliation['claims']
    repeated_outcome, = repeated.reconciliation['claims']
    assert first_outcome['links_created'] == 2
    assert repeated_outcome['claim_id'] == first_outcome['claim_id']
    assert repeated_outcome['outcome'] == 'no_new_evidence'
    assert repeated_outcome['evidence_created'] == repeated_outcome['links_created'] == 0
    claim_id = UUID(first_outcome['claim_id'])
    linked = db_session.execute(
        select(ClaimEvidence, Evidence).join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
        .where(ClaimEvidence.claim_id == claim_id)
    ).all()
    assert len(linked) == 2
    assert {(link.relation.value, row.source_id) for link, row in linked} == {
        ('supports', source.id), ('contradicts', contrary_source.id),
    }
    assert all(row.status.value == 'draft' and not row.human_reviewed for _, row in linked)
    assert db_session.scalars(select(EvidenceConflict).where(EvidenceConflict.claim_id == claim_id)).all() == []
    assert all('conflicts_recorded' not in record.reconciliation for record in (first, repeated))
