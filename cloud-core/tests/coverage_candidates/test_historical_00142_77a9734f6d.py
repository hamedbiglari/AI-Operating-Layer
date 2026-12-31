"""Database regressions for linking web-search runs to knowledge updates."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.document import Document
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.models.source import Source
from app.services import knowledge_web_search_service as search


@pytest.fixture
def make_knowledge(client):
    def create(account, name):
        response = client.post(
            '/api/v1/knowledge',
            headers=account['headers'],
            json={'canonical_name': name, 'object_type': 'topic'},
        )
        assert response.status_code == 201, response.text
        return UUID(response.json()['id'])

    return create


def _document(db, knowledge, title):
    source = Source(organization_id=knowledge.organization_id, source_type='web', title=title)
    db.add(source)
    db.flush()
    document = Document(organization_id=knowledge.organization_id, source_id=source.id, title=title)
    db.add(document)
    db.flush()
    return document


def _run(db, knowledge, *documents):
    run = KnowledgeWebSearchRun(
        organization_id=knowledge.organization_id,
        owner_user_id=knowledge.owner_user_id,
        knowledge_object_id=knowledge.id,
        mode='manual_update',
        status='completed',
    )
    db.add(run)
    db.flush()
    for position, document in enumerate(documents, start=1):
        url = f'https://example.invalid/{position}'
        db.add(KnowledgeWebSearchResult(
            organization_id=knowledge.organization_id,
            run_id=run.id,
            url=url,
            normalized_url=url,
            url_hash=search.url_hash(url),
            source_id=document.source_id,
            position=position,
        ))
    db.flush()
    return run.id


def _job(db, knowledge):
    policy = AIRoutingPolicy(
        organization_id=knowledge.organization_id, name='Update policy', mode='manual_single',
    )
    db.add(policy)
    db.flush()
    job = AIJob(
        organization_id=knowledge.organization_id,
        knowledge_object_id=knowledge.id,
        job_key='link-search-runs',
        goal='Update knowledge from selected documents',
        policy_id=policy.id,
    )
    db.add(job)
    db.flush()
    return job.id


def _run_states(db, run_ids):
    rows = db.execute(select(
        KnowledgeWebSearchRun.id,
        KnowledgeWebSearchRun.knowledge_update_job_id,
        KnowledgeWebSearchRun.knowledge_update_status,
    ).where(KnowledgeWebSearchRun.id.in_(run_ids)))
    return {run_id: (job_id, status) for run_id, job_id, status in rows}


@pytest.mark.parametrize('selection', ['empty', 'unknown', 'foreign', 'unmatched'])
def test_link_runs_to_update_leaves_run_untouched_without_a_match(
    db_session, register_org, make_knowledge, selection,
):
    knowledge_id = make_knowledge(register_org(), 'Local topic')
    knowledge = db_session.get(KnowledgeObject, knowledge_id)
    organization_id = knowledge.organization_id
    linked_document = _document(db_session, knowledge, 'Document from search')
    run_id = _run(db_session, knowledge, linked_document)
    job_id = _job(db_session, knowledge)

    if selection == 'foreign':
        foreign_id = make_knowledge(register_org(), 'Foreign topic')
        foreign_knowledge = db_session.get(KnowledgeObject, foreign_id)
        document_ids = [_document(db_session, foreign_knowledge, 'Foreign document').id]
    elif selection == 'unmatched':
        document_ids = [_document(db_session, knowledge, 'Document outside search').id]
    elif selection == 'unknown':
        document_ids = [uuid4()]
    else:
        document_ids = []

    assert search.link_runs_to_update(
        db_session,
        organization_id=organization_id,
        knowledge_object_id=knowledge_id,
        document_ids=document_ids,
        job_id=job_id,
    ) == []
    assert _run_states(db_session, [run_id]) == {run_id: (None, 'not_started')}


def test_link_runs_to_update_queues_distinct_matching_runs_across_batches(
    db_session, register_org, make_knowledge, monkeypatch,
):
    monkeypatch.setattr(search, '_ID_QUERY_BATCH_SIZE', 1)
    account = register_org()
    knowledge_id = make_knowledge(account, 'Target topic')
    sibling_id = make_knowledge(account, 'Sibling topic')
    knowledge = db_session.get(KnowledgeObject, knowledge_id)
    sibling = db_session.get(KnowledgeObject, sibling_id)
    first = _document(db_session, knowledge, 'First selected document')
    second = _document(db_session, knowledge, 'Second selected document')
    omitted = _document(db_session, knowledge, 'Unselected document')
    shared_run = _run(db_session, knowledge, first, second)
    second_run = _run(db_session, knowledge, second)
    omitted_run = _run(db_session, knowledge, omitted)
    sibling_run = _run(db_session, sibling, first)
    job_id = _job(db_session, knowledge)
    matching_ids = sorted([shared_run, second_run], key=str)

    assert search.link_runs_to_update(
        db_session,
        organization_id=knowledge.organization_id,
        knowledge_object_id=knowledge_id,
        document_ids=[second.id, first.id, second.id],
        job_id=job_id,
    ) == matching_ids
    assert _run_states(db_session, [*matching_ids, omitted_run, sibling_run]) == {
        shared_run: (job_id, 'queued'),
        second_run: (job_id, 'queued'),
        omitted_run: (None, 'not_started'),
        sibling_run: (None, 'not_started'),
    }
