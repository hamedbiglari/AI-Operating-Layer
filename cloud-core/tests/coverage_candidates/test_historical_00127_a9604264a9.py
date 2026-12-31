import re
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.integrations.research.scholarly import ScholarlyRecord
from app.models.enums import EvidenceDirectness, EvidenceStatus, EvidenceStrength
from app.models.evidence import Evidence
from app.models.knowledge_object import KnowledgeObject
from app.models.research_dependency import ResearchIteration
from app.models.source import Source
from app.services import federated_research_service as service


class LocalProvider:
    name = 'pubmed'

    def search(self, query, *, limit):
        return [
            ScholarlyRecord(
                provider=self.name,
                external_id='review-fixture',
                title='Controlled trial of manna syrup',
            )
        ]


@pytest.fixture
def research_actor(funded_register_org):
    org = funded_register_org()
    return UUID(org['organization']['id']), UUID(org['user']['id'])


def _add_candidate(db, source, route='direct_subject'):
    evidence = Evidence(
        organization_id=source.organization_id,
        source_id=source.id,
        summary='The study measured a clinical response.',
        status=EvidenceStatus.PENDING_REVIEW,
        directness=EvidenceDirectness.INDIRECT,
        evidence_route=route,
    )
    db.add(evidence)
    db.flush()
    return evidence


@pytest.fixture
def pending_candidate(db_session, research_actor):
    organization_id, _ = research_actor
    source = Source(
        organization_id=organization_id,
        source_type='scientific_paper',
        title='A paper without a federated search hit',
        review_status='in_review',
    )
    db_session.add(source)
    db_session.flush()
    return source, _add_candidate(db_session, source)


def _review(db, evidence, *, decision='approve', subject=None, strength=None, organization_id=None):
    return service.review_candidate(
        db,
        organization_id=organization_id or evidence.organization_id,
        evidence_id=evidence.id,
        decision=decision,
        subject_tested=subject,
        evidence_strength=strength,
        note=None,
    )


def _search_source(db, research_actor, canonical_name):
    organization_id, actor = research_actor
    knowledge_object_id = None
    if canonical_name is not None:
        knowledge_object = KnowledgeObject(
            organization_id=organization_id,
            owner_user_id=actor,
            canonical_name=canonical_name,
            slug=f'alhagi-{uuid4().hex}',
            object_type='plant',
        )
        db.add(knowledge_object)
        db.flush()
        knowledge_object_id = knowledge_object.id
    question = service.create_question(
        db,
        organization_id=organization_id,
        actor=actor,
        knowledge_object_id=knowledge_object_id,
        subject='Manna',
        providers=[LocalProvider()],
    )
    source_ids = question['routes']['direct_subject']['source_ids']
    assert len(source_ids) == 1
    source = db.get(Source, UUID(source_ids[0]))
    assert source is not None
    return source, knowledge_object_id


def test_rejection_updates_source_only_after_last_pending_candidate(db_session, pending_candidate):
    source, first = pending_candidate
    second = _add_candidate(db_session, source)
    source_id, first_id, second_id = source.id, first.id, second.id

    assert _review(db_session, first, decision='reject').id == first_id
    db_session.expire_all()
    rejected = db_session.get(Evidence, first_id)
    assert rejected.status == EvidenceStatus.REJECTED
    assert rejected.subject_tested is None
    assert rejected.human_reviewed is False
    assert db_session.get(Evidence, second_id).status == EvidenceStatus.PENDING_REVIEW
    assert db_session.get(Source, source_id).review_status == 'in_review'

    _review(db_session, second, decision='reject')
    db_session.expire_all()
    assert db_session.get(Evidence, second_id).status == EvidenceStatus.REJECTED
    assert db_session.get(Source, source_id).review_status == 'reviewed'

    with pytest.raises(HTTPException) as error:
        _review(db_session, rejected, subject='Manna')
    assert (error.value.status_code, error.value.detail) == (
        409, 'Only pending candidates can be reviewed here.',
    )


@pytest.mark.parametrize(
    ('decision', 'subject', 'detail'),
    [
        ('defer', 'Manna', 'decision must be approve or reject'),
        ('approve', None, 'State what the study actually tested (subject_tested).'),
        ('approve', ' \t ', 'State what the study actually tested (subject_tested).'),
    ],
)
def test_invalid_review_preserves_pending_candidate(db_session, pending_candidate, decision, subject, detail):
    source, evidence = pending_candidate
    with pytest.raises(HTTPException) as error:
        _review(db_session, evidence, decision=decision, subject=subject)
    assert (error.value.status_code, error.value.detail) == (422, detail)
    db_session.refresh(evidence)
    db_session.refresh(source)
    assert evidence.status == EvidenceStatus.PENDING_REVIEW
    assert evidence.subject_tested is None
    assert evidence.human_reviewed is False
    assert source.review_status == 'in_review'


def test_review_cannot_reject_another_organizations_candidate(db_session, pending_candidate, register_org):
    source, evidence = pending_candidate
    other_org = register_org()
    with pytest.raises(HTTPException) as error:
        _review(db_session, evidence, decision='reject', organization_id=UUID(other_org['organization']['id']))
    assert (error.value.status_code, error.value.detail) == (404, 'Evidence not found.')
    db_session.refresh(evidence)
    db_session.refresh(source)
    assert evidence.status == EvidenceStatus.PENDING_REVIEW
    assert source.review_status == 'in_review'


def test_approval_without_search_hit_downgrades_direct_route_and_persists_strength(db_session, pending_candidate):
    source, evidence = pending_candidate
    description = 'Manna preparation ' + 'x' * 300
    reviewed = _review(db_session, evidence, subject=f'  {description}  ', strength=EvidenceStrength.LOW.value)
    db_session.refresh(source)
    assert reviewed.status == EvidenceStatus.VERIFIED
    assert reviewed.human_reviewed is True
    assert reviewed.subject_tested == description[:300]
    assert reviewed.evidence_route == 'co_occurrence'
    assert reviewed.directness == EvidenceDirectness.INDIRECT
    assert reviewed.evidence_strength == EvidenceStrength.LOW
    assert source.review_status == 'reviewed'


@pytest.mark.parametrize(
    ('canonical_name', 'subject_tested', 'route', 'expected_route', 'directness'),
    [
        (None, '  MANNA syrup  ', 'direct_subject', 'direct_subject', EvidenceDirectness.DIRECT),
        ('Alhagi pseudalhagi', 'ALHAGI PSEUDALHAGI', 'direct_subject', 'direct_subject', EvidenceDirectness.DIRECT),
        (None, 'Mannitol', 'direct_subject', 'co_occurrence', EvidenceDirectness.INDIRECT),
        (None, 'Manna', 'compound_human', 'compound_human', EvidenceDirectness.INDIRECT),
    ],
    ids=['question-subject', 'canonical-name', 'different-subject', 'compound-route'],
)
def test_approval_respects_search_subject_and_evidence_route(
    db_session, research_actor, canonical_name, subject_tested, route, expected_route, directness,
):
    source, _ = _search_source(db_session, research_actor, canonical_name)
    reviewed = _review(db_session, _add_candidate(db_session, source, route), subject=subject_tested)
    db_session.refresh(source)
    assert reviewed.status == EvidenceStatus.VERIFIED
    assert reviewed.human_reviewed is True
    assert reviewed.subject_tested == subject_tested.strip()
    assert reviewed.evidence_route == expected_route
    assert reviewed.directness == directness
    assert reviewed.evidence_strength == EvidenceStrength.VERY_LOW
    assert source.review_status == 'reviewed'


@pytest.fixture
def missing_lookup(db_session, monkeypatch):
    def simulate(model, row_id):
        original_get = db_session.get
        misses = []

        def get_with_missing_row(entity, ident, *args, **kwargs):
            if entity is model and ident == row_id:
                misses.append(ident)
                return None
            return original_get(entity, ident, *args, **kwargs)

        monkeypatch.setattr(db_session, 'get', get_with_missing_row)
        return misses

    return simulate


@pytest.mark.parametrize(
    ('subject_tested', 'expected_route', 'expected_directness'),
    [
        ('Manna syrup', 'direct_subject', EvidenceDirectness.DIRECT),
        ('Alhagi pseudalhagi', 'co_occurrence', EvidenceDirectness.INDIRECT),
    ],
    ids=['question-subject-still-matches', 'unavailable-canonical-name-does-not-match'],
)
def test_approval_uses_question_subject_when_knowledge_lookup_misses(
    db_session, research_actor, missing_lookup, subject_tested, expected_route, expected_directness,
):
    source, knowledge_object_id = _search_source(db_session, research_actor, 'Alhagi pseudalhagi')
    evidence = _add_candidate(db_session, source)
    evidence_id = evidence.id
    misses = missing_lookup(KnowledgeObject, knowledge_object_id)

    assert _review(db_session, evidence, subject=subject_tested).id == evidence_id

    assert misses == [knowledge_object_id]
    db_session.expire_all()
    persisted = db_session.get(Evidence, evidence_id)
    assert persisted.status == EvidenceStatus.VERIFIED
    assert persisted.human_reviewed is True
    assert persisted.subject_tested == subject_tested
    assert persisted.evidence_route == expected_route
    assert persisted.directness == expected_directness
    assert source.review_status == 'reviewed'


def test_rejection_persists_when_source_lookup_misses(db_session, pending_candidate, missing_lookup):
    source, evidence = pending_candidate
    source_id, evidence_id = source.id, evidence.id
    misses = missing_lookup(Source, source_id)

    assert _review(db_session, evidence, decision='reject').id == evidence_id

    assert misses == [source_id]
    db_session.expire_all()
    persisted = db_session.get(Evidence, evidence_id)
    assert persisted.status == EvidenceStatus.REJECTED
    assert persisted.source_id == source_id
    assert persisted.subject_tested is None
    assert persisted.human_reviewed is False
    assert source.review_status == 'in_review'


def test_find_more_broadens_search_and_records_another_iteration(db_session, research_actor):
    organization_id, actor = research_actor
    providers = [LocalProvider()]
    question = service.create_question(
        db_session, organization_id=organization_id, actor=actor, knowledge_object_id=None,
        subject='Manna', outcome='response', population='adult', providers=providers,
    )
    question_id = UUID(question['research_question_id'])
    initial = question['routes']['direct_subject']
    broadened = service.find_more(
        db_session, organization_id=organization_id, actor=actor, question_id=question_id,
        route='direct_subject', extra_terms=['Alhagi manna'], providers=providers,
    )

    assert re.search(r'\badult\b', initial['query'], flags=re.IGNORECASE)
    assert not re.search(r'\badult\b', broadened['query'], flags=re.IGNORECASE)
    assert 'Alhagi manna' in broadened['query']
    assert 'response' in broadened['query']
    assert broadened['research_query_id'] != initial['research_query_id']
    iterations = db_session.scalars(
        select(ResearchIteration)
        .where(
            ResearchIteration.organization_id == organization_id,
            ResearchIteration.research_question_id == question_id,
            ResearchIteration.route == 'direct_subject',
        )
        .order_by(ResearchIteration.iteration)
    ).all()
    assert [str(row.research_query_id) for row in iterations] == [
        initial['research_query_id'], broadened['research_query_id'],
    ]
    assert iterations[1].iteration > iterations[0].iteration
