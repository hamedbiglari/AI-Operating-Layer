from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.claim_evidence import ClaimEvidence
from app.models.evidence import Evidence, EvidenceDirectness
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_schema import Category, KnowledgeSection, SectionDefinition, SectionPropagation
from app.models.publication import Publication, PublicationSentence
from app.services.knowledge_query_service import claim_evidence, section_applicability, unsupported_statements
from tests.test_v4_context_synthesis import _topic_with_claims


@pytest.fixture
def owner(register_org):
    registration = register_org()
    return UUID(registration['organization']['id']), registration['headers']


def _add_topic(db, organization_id, slug, category_id=None):
    topic = KnowledgeObject(
        organization_id=organization_id,
        canonical_name=slug.capitalize(),
        slug=slug,
        object_type='plant',
        category_id=category_id,
    )
    db.add(topic)
    db.flush()
    return topic


def test_unsupported_statements_requires_a_publication_or_topic(db_session, owner):
    organization_id, _ = owner
    with pytest.raises(HTTPException) as error:
        unsupported_statements(db_session, organization_id=organization_id)
    assert (error.value.status_code, error.value.detail) == (422, 'Name a publication or a topic.')


def test_unsupported_statements_selects_latest_version_and_reports_audit(db_session, owner):
    organization_id, _ = owner
    topic = _add_topic(db_session, organization_id, 'sage')
    scope = {'organization_id': organization_id, 'knowledge_object_id': topic.id}
    assert unsupported_statements(db_session, **scope) == {
        'publication_id': None,
        'sentences': [],
        'note': 'This topic has no publication yet, so there are no statements to check.',
    }

    latest = Publication(**scope, publication_version=2, title='Second edition')
    older = Publication(**scope, publication_version=1, title='First edition')
    db_session.add_all([latest, older])
    db_session.flush()
    db_session.add_all([
        PublicationSentence(organization_id=organization_id, publication_id=latest.id,
                            position=3, text='An unsupported interpretation.', kind='interpretation',
                            evidence_unavailable=True),
        PublicationSentence(organization_id=organization_id, publication_id=latest.id,
                            position=1, text='An unsupported fact.', kind='factual',
                            evidence_unavailable=True),
        PublicationSentence(organization_id=organization_id, publication_id=latest.id,
                            position=2, text='A fact with a missing citation.', kind='factual'),
        PublicationSentence(organization_id=organization_id, publication_id=older.id,
                            position=1, text='An earlier unsupported fact.', kind='factual',
                            evidence_unavailable=True),
    ])
    db_session.flush()

    result = unsupported_statements(db_session, **scope)
    assert result['publication_id'] == str(latest.id)
    assert result['sentences'] == [
        {'position': 1, 'text': 'An unsupported fact.', 'kind': 'factual'},
        {'position': 3, 'text': 'An unsupported interpretation.', 'kind': 'interpretation'},
    ]
    assert result['sentences_missing_a_citation'] == [2]
    assert result['integrity_checks']['every_citation_required_sentence_has_a_citation_or_is_marked'] is False
    assert result['integrity_checks']['no_citation_number_is_dangling'] is True
    assert result['coverage']['citation_presence'] == 0.0
    assert result['coverage']['citation_validity'] is None
    assert result['coverage']['citation_support'] is None

    explicit = unsupported_statements(db_session, **scope, publication_id=older.id)
    assert explicit['publication_id'] == str(older.id)
    assert explicit['sentences'] == [
        {'position': 1, 'text': 'An earlier unsupported fact.', 'kind': 'factual'},
    ]
    assert explicit['sentences_missing_a_citation'] == []


def test_unsupported_statements_rejects_foreign_publication(db_session, owner, register_org):
    organization_id, _ = owner
    other_id = UUID(register_org()['organization']['id'])
    topic = _add_topic(db_session, organization_id, 'sage')
    publication = Publication(organization_id=organization_id, knowledge_object_id=topic.id, title='Sage')
    db_session.add(publication)
    db_session.flush()

    assert unsupported_statements(db_session, organization_id=other_id, knowledge_object_id=topic.id)['publication_id'] is None
    with pytest.raises(HTTPException) as error:
        unsupported_statements(db_session, organization_id=other_id, publication_id=publication.id)
    assert (error.value.status_code, error.value.detail) == (404, 'Publication not found.')


def test_section_applicability_reports_pending_and_reviewed_siblings(db_session, owner, register_org):
    organization_id, _ = owner
    other_id = UUID(register_org()['organization']['id'])
    category = Category(organization_id=organization_id, name='Herbs', slug='herbs')
    db_session.add(category)
    db_session.flush()
    scope = {'organization_id': organization_id, 'category_id': category.id, 'section_key': 'soil'}

    with pytest.raises(HTTPException) as error:
        section_applicability(db_session, **scope)
    assert (error.value.status_code, error.value.detail) == (404, "That section is not in this category's schema.")

    definition = SectionDefinition(organization_id=organization_id, category_id=category.id,
                                   key='soil', title='Soil requirements', origin='discovered')
    db_session.add(definition)
    db_session.flush()
    assert section_applicability(db_session, **scope)['topics'] == []
    with pytest.raises(HTTPException) as foreign_error:
        section_applicability(db_session, **(scope | {'organization_id': other_id}))
    assert foreign_error.value.status_code == 404

    sage = _add_topic(db_session, organization_id, 'sage', category.id)
    mint = _add_topic(db_session, organization_id, 'mint', category.id)
    _add_topic(db_session, organization_id, 'thyme')
    proposal = SectionPropagation(organization_id=organization_id, section_definition_id=definition.id,
                                  knowledge_object_id=mint.id, state='pending')
    db_session.add(proposal)
    db_session.flush()

    result = section_applicability(db_session, **scope)
    assert (result['section_key'], result['title'], result['origin']) == ('soil', 'Soil requirements', 'discovered')
    expected = {
        str(sage.id): {'knowledge_object_id': str(sage.id), 'name': 'Sage', 'cell_status': None,
                       'rationale': None, 'proposal_state': None},
        str(mint.id): {'knowledge_object_id': str(mint.id), 'name': 'Mint', 'cell_status': None,
                       'rationale': None, 'proposal_state': 'pending'},
    }
    assert {row['knowledge_object_id']: row for row in result['topics']} == expected
    assert db_session.scalar(select(KnowledgeSection).where(
        KnowledgeSection.knowledge_object_id == mint.id, KnowledgeSection.section_key == 'soil',
    )) is None

    rationale = 'This topic concerns hydroponic cultivation.'
    proposal.state = 'evaluated'
    proposal.resulting_status = 'not_applicable'
    db_session.add(KnowledgeSection(organization_id=organization_id, knowledge_object_id=mint.id,
                                    section_definition_id=definition.id, section_key='soil',
                                    title=definition.title, status='not_applicable', rationale=rationale))
    db_session.flush()

    expected[str(mint.id)].update(cell_status='not_applicable', rationale=rationale, proposal_state='evaluated')
    reviewed = section_applicability(db_session, **scope)
    assert {row['knowledge_object_id']: row for row in reviewed['topics']} == expected


def test_claim_evidence_rejects_missing_and_foreign_claims(db_session, client, owner, register_org):
    organization_id, headers = owner
    other_id = UUID(register_org()['organization']['id'])
    _, claims = _topic_with_claims(client, headers, db_session, n=1, contested=0)
    for tenant_id, claim_id in [(organization_id, uuid4()), (other_id, UUID(claims[0]['id']))]:
        with pytest.raises(HTTPException) as error:
            claim_evidence(db_session, organization_id=tenant_id, claim_id=claim_id)
        assert (error.value.status_code, error.value.detail) == (404, 'Claim not found.')


def test_claim_evidence_counts_verified_direct_support_and_reflects_link_removal(db_session, client, owner):
    organization_id, headers = owner
    _, claims = _topic_with_claims(client, headers, db_session, n=1, contested=0)
    claim_id = UUID(claims[0]['id'])
    link = db_session.execute(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim_id)).scalar_one()
    evidence = db_session.get(Evidence, link.evidence_id)
    evidence.directness = EvidenceDirectness('direct')
    db_session.flush()

    result = claim_evidence(db_session, organization_id=organization_id, claim_id=claim_id)
    assert result['claim_id'] == str(claim_id)
    assert result['claim'] == 'contains compound 0'
    assert result['evidence'] == [{
        'evidence_id': str(evidence.id),
        'relation': 'supports',
        'status': 'verified',
        'directness': 'direct',
        'strength': 'moderate',
        'summary': evidence.summary,
        'page': None,
    }]
    assert result['verified_direct_support'] == 1
    assert result['external_search']['run'] is False

    db_session.delete(link)
    db_session.flush()
    unlinked = claim_evidence(db_session, organization_id=organization_id, claim_id=claim_id)
    assert unlinked['claim_id'] == str(claim_id)
    assert unlinked['evidence'] == []
    assert unlinked['verified_direct_support'] == 0
    assert unlinked['external_search']['run'] is False
