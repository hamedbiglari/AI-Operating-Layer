from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.entity import Entity
from app.models.enums import EvidenceRelation, EvidenceStatus
from app.models.evidence import Evidence
from app.models.knowledge_object import KnowledgeObject
from app.models.organization import Organization
from app.models.publication import (
    Publication,
    PublicationReference,
    PublicationSentence,
    SentenceSource,
)
from app.models.source import Source
from app.services.publication_service import (
    _sources_for_claim,
    add_sentence,
    create_publication,
    integrity_audit,
)


def _insert(db, row):
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def make_topic(db_session):
    def make():
        org = _insert(db_session, Organization(name='Publication tests', slug=uuid4().hex))
        return _insert(db_session, KnowledgeObject(
            organization_id=org.id, canonical_name='Test botanical topic',
            slug='test-botanical-topic', object_type='plant', version=7,
        ))

    return make


@pytest.fixture
def topic(make_topic):
    return make_topic()


@pytest.fixture
def publication(db_session, topic):
    return create_publication(
        db_session, organization_id=topic.organization_id,
        knowledge_object_id=topic.id, title=None,
    )


def _publication_args(publication):
    return {'organization_id': publication.organization_id, 'publication_id': publication.id}


def _make_claim(db, topic):
    entity = _insert(db, Entity(
        organization_id=topic.organization_id, knowledge_object_id=topic.id,
        canonical_name=f'Test ingredient {uuid4().hex}', entity_type='ingredient',
    ))
    return _insert(db, Claim(
        organization_id=topic.organization_id, knowledge_object_id=topic.id,
        subject_entity_id=entity.id, predicate='contains', object_value='mannitol',
        claim_type='composition',
    ))


def _make_source(db, organization_id, title):
    return _insert(db, Source(
        organization_id=organization_id, title=title, source_type='scientific_paper',
    ))


def _attach_evidence(db, claim, source, *, status=EvidenceStatus.VERIFIED,
                     relation=EvidenceRelation.SUPPORTS):
    evidence = _insert(db, Evidence(
        organization_id=claim.organization_id, source_id=source.id,
        status=status, summary=f'Finding from {source.title}',
    ))
    _insert(db, ClaimEvidence(
        organization_id=claim.organization_id, claim_id=claim.id,
        evidence_id=evidence.id, relation=relation,
    ))
    return evidence


@pytest.mark.parametrize('foreign_topic', [False, True], ids=['missing', 'foreign'])
def test_create_publication_hides_missing_or_foreign_topic(db_session, topic, make_topic, foreign_topic):
    object_id = make_topic().id if foreign_topic else uuid4()
    with pytest.raises(HTTPException) as caught:
        create_publication(db_session, organization_id=topic.organization_id,
                           knowledge_object_id=object_id, title=None)
    assert (caught.value.status_code, caught.value.detail) == (404, 'Knowledge object not found.')
    assert db_session.scalars(select(Publication).where(
        Publication.knowledge_object_id == object_id,
    )).all() == []


@pytest.mark.parametrize('closed_status', ['published', 'resolved'])
def test_create_publication_supersedes_prior_version_and_preserves_its_reference(
    db_session, topic, publication, closed_status,
):
    assert (publication.publication_version, publication.title, publication.knowledge_version) == (
        1, topic.canonical_name, 7,
    )
    source = _make_source(db_session, topic.organization_id, 'Original reference')
    original_reference = _insert(db_session, PublicationReference(
        **_publication_args(publication), source_id=source.id, reference_number=1,
    ))
    publication.status = closed_status
    topic.version = 8
    db_session.flush()

    new = create_publication(db_session, organization_id=topic.organization_id,
                             knowledge_object_id=topic.id, title='x' * 501, language='fa')
    db_session.refresh(publication)
    db_session.refresh(original_reference)
    assert new.id != publication.id
    assert (new.publication_version, new.status, new.title, new.language, new.knowledge_version) == (
        2, 'draft', 'x' * 500, 'fa', 8,
    )
    assert (publication.status, publication.knowledge_version) == ('superseded', 7)
    assert (original_reference.publication_id, original_reference.reference_number,
            original_reference.source_id) == (publication.id, 1, source.id)
    assert db_session.scalars(select(PublicationReference).where(
        PublicationReference.publication_id == new.id,
    )).all() == []


def test_sources_for_claim_filters_relation_and_tenant(db_session, topic, make_topic):
    claim = _make_claim(db_session, topic)
    verified = _make_source(db_session, topic.organization_id, 'Verified paper')
    draft = _make_source(db_session, topic.organization_id, 'Draft paper')
    contrary = _make_source(db_session, topic.organization_id, 'Contrary paper')
    verified_evidence = _attach_evidence(db_session, claim, verified)
    draft_evidence = _attach_evidence(db_session, claim, draft, status=EvidenceStatus.DRAFT)
    _attach_evidence(db_session, claim, contrary, relation=EvidenceRelation.CONTRADICTS)

    links = _sources_for_claim(db_session, topic.organization_id, claim.id)
    assert len(links) == 2
    assert {link['source_id']: link for link in links} == {
        verified.id: dict(source_id=verified.id, evidence_id=verified_evidence.id,
                          claim_id=claim.id, directness='direct', support='supports'),
        draft.id: dict(source_id=draft.id, evidence_id=draft_evidence.id,
                       claim_id=claim.id, directness='direct', support='unverified'),
    }
    assert _sources_for_claim(db_session, make_topic().organization_id, claim.id) == []


@pytest.mark.parametrize('status', ['published', 'superseded'])
def test_add_sentence_rejects_closed_version(db_session, publication, status):
    publication.status = status
    db_session.flush()
    with pytest.raises(HTTPException) as caught:
        add_sentence(db_session, **_publication_args(publication), text='A new finding.')
    assert caught.value.status_code == 409
    assert caught.value.detail == 'This publication version is closed; create a new version.'
    assert db_session.scalars(select(PublicationSentence).where(
        PublicationSentence.publication_id == publication.id,
    )).all() == []


@pytest.mark.parametrize(('case', 'status', 'detail'), [
    ('foreign_primary', 404, 'Claim not found.'),
    ('extra_claim_without_primary', 422, 'Additional claims need a primary claim.'),
    ('missing_extra_claim', 404, 'Claim not found.'),
    ('foreign_extra_claim', 404, 'Claim not found.'),
    ('source_without_claim', 422, 'A source can only be attached through the claim it supports.'),
    ('unrelated_source', 409, 'That source does not support this claim; it cannot be cited for it.'),
])
def test_add_sentence_rejects_invalid_claim_or_source(
    db_session, topic, publication, make_topic, case, status, detail,
):
    primary = _make_claim(db_session, topic)
    foreign = _make_claim(db_session, make_topic())
    other = _make_claim(db_session, topic)
    unrelated = _make_source(db_session, topic.organization_id, 'Supports a different claim')
    _attach_evidence(db_session, other, unrelated)
    options = {
        'foreign_primary': dict(claim_id=foreign.id),
        'extra_claim_without_primary': dict(additional_claim_ids=[primary.id]),
        'missing_extra_claim': dict(claim_id=primary.id, additional_claim_ids=[uuid4()]),
        'foreign_extra_claim': dict(claim_id=primary.id, additional_claim_ids=[foreign.id]),
        'source_without_claim': dict(extra_source_ids=[unrelated.id]),
        'unrelated_source': dict(claim_id=primary.id, extra_source_ids=[unrelated.id]),
    }
    publication_args = _publication_args(publication)
    # Match the caller's rollback for errors raised after the service flushes a sentence.
    with pytest.raises(HTTPException) as caught:
        with db_session.begin_nested():
            add_sentence(db_session, **publication_args, text='Rejected sentence.', **options[case])
    assert (caught.value.status_code, caught.value.detail) == (status, detail)
    assert db_session.scalars(select(PublicationSentence).where(
        PublicationSentence.publication_id == publication.id,
    )).all() == []


def test_add_sentence_merges_claim_sources_and_preserves_winning_provenance(db_session, topic, publication):
    primary = _make_claim(db_session, topic)
    secondary = _make_claim(db_session, topic)
    shared = _make_source(db_session, topic.organization_id, 'Shared paper')
    first_only = _make_source(db_session, topic.organization_id, 'Primary paper')
    second_only = _make_source(db_session, topic.organization_id, 'Secondary paper')
    draft = _attach_evidence(db_session, primary, shared, status=EvidenceStatus.DRAFT)
    winner = _attach_evidence(db_session, secondary, shared)
    first = _attach_evidence(db_session, primary, first_only)
    second = _attach_evidence(db_session, secondary, second_only)

    args = _publication_args(publication)
    provisional = add_sentence(db_session, **args, text='  Preliminary finding.  ',
                               claim_id=primary.id, extra_source_ids=[shared.id])
    assert (provisional['position'], provisional['text'], provisional['evidence_unavailable']) == (
        0, 'Preliminary finding.', False,
    )
    assert {item['evidence_id']: item['support'] for item in provisional['sources']} == {
        str(draft.id): 'unverified', str(first.id): 'supports',
    }
    result = add_sentence(db_session, **args, text='  Combined finding.  ', paragraph=2,
                          claim_id=primary.id, additional_claim_ids=[secondary.id, primary.id],
                          extra_source_ids=[second_only.id, shared.id, first_only.id])

    assert (result['position'], result['paragraph'], result['text'], result['claim_id']) == (
        1, 2, 'Combined finding.', str(primary.id),
    )
    assert result['evidence_unavailable'] is False
    assert result['resolved'] is False
    assert len(result['sources']) == 3
    assert {item['source_id']: (item['evidence_id'], item['support'], item['directness'])
            for item in result['sources']} == {
        str(shared.id): (str(winner.id), 'supports', 'direct'),
        str(first_only.id): (str(first.id), 'supports', 'direct'),
        str(second_only.id): (str(second.id), 'supports', 'direct'),
    }
    links = db_session.scalars(select(SentenceSource).where(
        SentenceSource.publication_sentence_id == UUID(result['id']),
    )).all()
    assert {link.source_id: link.claim_id for link in links} == {
        shared.id: secondary.id, first_only.id: primary.id, second_only.id: secondary.id,
    }


def test_add_sentence_marks_factual_text_with_only_unverified_evidence(db_session, topic, publication):
    claim = _make_claim(db_session, topic)
    source = _make_source(db_session, topic.organization_id, 'Unreviewed paper')
    evidence = _attach_evidence(db_session, claim, source, status=EvidenceStatus.DRAFT)
    args = _publication_args(publication)
    factual = add_sentence(db_session, **args, text='Preliminary fact.', claim_id=claim.id)
    heading = add_sentence(db_session, **args, text='Introduction', kind='heading')
    assert factual['evidence_unavailable'] is True
    assert factual['citation_numbers'] is None
    assert factual['sources'] == [dict(source_id=str(source.id), evidence_id=str(evidence.id),
                                       support='unverified', directness='direct')]
    assert heading['evidence_unavailable'] is False
    assert heading['sources'] == []


def test_integrity_audit_reports_missing_citations_and_out_of_order_first_use(db_session, publication):
    args = _publication_args(publication)
    first_source = _make_source(db_session, publication.organization_id, 'Title-only source')
    second_source = _make_source(db_session, publication.organization_id, 'Another source')
    for number, source, fields in [(1, first_source, {}), (2, second_source, {'year': 2024})]:
        _insert(db_session, PublicationReference(
            **args, source_id=source.id, reference_number=number, metadata_={'fields_used': fields},
        ))
    first = _insert(db_session, PublicationSentence(
        **args, position=0, kind='factual', text='First cited sentence.', citation_numbers=[2],
    ))
    second = _insert(db_session, PublicationSentence(
        **args, position=1, kind='factual', text='Second cited sentence.', citation_numbers=[1, 2],
    ))
    missing = _insert(db_session, PublicationSentence(
        **args, position=2, kind='factual', text='Needs a citation.',
    ))
    marked = add_sentence(db_session, **args, text='Evidence is unavailable here.')
    add_sentence(db_session, **args, text='Introduction', kind='heading')
    assert marked['evidence_unavailable'] is True
    _insert(db_session, SentenceSource(
        organization_id=publication.organization_id, publication_sentence_id=first.id,
        source_id=second_source.id, support='supports',
    ))
    repeated_link = _insert(db_session, SentenceSource(
        organization_id=publication.organization_id, publication_sentence_id=second.id,
        source_id=second_source.id, support='unverified',
    ))

    audit = integrity_audit(db_session, **args)
    assert audit['publication_id'] == str(publication.id)
    assert audit['sentences'] == 5
    assert audit['citation_required_sentences'] == 4
    assert audit['sentences_with_citations'] == 2
    assert audit['sentences_marked_evidence_unavailable'] == 1
    assert audit['sentences_missing_a_citation'] == [2]
    assert audit['references'] == audit['cited_numbers'] == 2
    assert audit['dangling_numbers'] == audit['uncited_references'] == []
    assert audit['references_with_only_a_title'] == [1]
    coverage = audit['coverage']
    assert (coverage['citation_presence'], coverage['citation_validity'], coverage['citation_support']) == (
        50.0, 100.0, 50.0,
    )
    assert {name for name, passed in audit['checks'].items() if not passed} == {
        'every_citation_required_sentence_has_a_citation_or_is_marked',
        'numbering_follows_first_appearance',
        'every_cited_source_supports_its_sentence',
        'publication_is_resolved',
    }
    assert audit['passed'] is False

    first.citation_numbers = [1, 2]
    missing.evidence_unavailable = True
    repeated_link.support = 'supports'
    publication.status = 'resolved'
    db_session.flush()
    repaired = integrity_audit(db_session, **args)
    assert repaired['sentences_missing_a_citation'] == []
    assert repaired['sentences_marked_evidence_unavailable'] == 2
    assert repaired['references_with_only_a_title'] == [1]
    assert repaired['coverage']['citation_support'] == 100.0
    assert repaired['passed'] is True


def test_integrity_audit_empty_draft_has_no_coverage_denominators(db_session, publication):
    audit = integrity_audit(db_session, **_publication_args(publication))
    assert audit['sentences'] == audit['references'] == audit['cited_numbers'] == 0
    assert audit['sentences_missing_a_citation'] == audit['dangling_numbers'] == []
    assert [audit['coverage'][key] for key in (
        'citation_presence', 'citation_validity', 'citation_support',
    )] == [None, None, None]
    assert {name for name, passed in audit['checks'].items() if not passed} == {'publication_is_resolved'}
    assert audit['passed'] is False
