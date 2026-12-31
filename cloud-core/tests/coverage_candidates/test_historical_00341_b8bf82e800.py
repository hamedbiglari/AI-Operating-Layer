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








def test_sources_for_claim_omits_evidence_with_pending_source_removal(db_session, topic):
    claim = _make_claim(db_session, topic)
    retained_source = _make_source(db_session, topic.organization_id, 'Retained paper')
    removed_source = _make_source(db_session, topic.organization_id, 'Temporarily detached paper')
    retained = _attach_evidence(db_session, claim, retained_source)
    detached = _attach_evidence(db_session, claim, removed_source)
    args = (db_session, topic.organization_id, claim.id)
    retained_link = dict(source_id=retained_source.id, evidence_id=retained.id,
                         claim_id=claim.id, directness='direct', support='supports')
    detached_link = dict(source_id=removed_source.id, evidence_id=detached.id,
                         claim_id=claim.id, directness='direct', support='supports')

    before = _sources_for_claim(*args)
    assert len(before) == 2
    assert {link['source_id']: link for link in before} == {
        retained_source.id: retained_link, removed_source.id: detached_link,
    }

    # The column is NOT NULL. Exercise the guard with a pending ORM change.
    original_source_id = detached.source_id
    with db_session.no_autoflush:
        detached.source_id = None
        try:
            assert _sources_for_claim(*args) == [retained_link]
        finally:
            detached.source_id = original_source_id
