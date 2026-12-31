from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.integrations.research.scholarly import ScholarlyRecord
from app.models.ai_center import KnowledgeKeyword
from app.models.enums import ResearchMode
from app.models.keyword_trace import KeywordTrace
from app.models.research_dependency import ResearchIteration
from app.models.research_federation import ResearchQuery, ResearchQuestion
from app.services import federated_research_service as service
from app.services import research_project_service, research_task_service


class RecordingProvider:
    name = 'crossref'

    def __init__(self, records=()):
        self.records = tuple(records)
        self.calls = []

    def search(self, query, *, limit):
        self.calls.append((query, limit))
        return list(self.records)


@pytest.fixture
def research_account(funded_register_org):
    return funded_register_org()


@pytest.fixture
def project_and_task(db_session, research_account):
    organization_id = UUID(research_account['organization']['id'])
    actor_id = UUID(research_account['user']['id'])
    project = research_project_service.create_research_project(
        db_session,
        organization_id=organization_id,
        name='Manna research',
        objective='Find studies of response to manna',
        mode=ResearchMode.USER_DRIVEN,
        knowledge_gap_id=None,
        actor_user_id=actor_id,
        commit=False,
    )
    task = research_task_service.create_research_task(
        db_session,
        organization_id=organization_id,
        research_project_id=project.id,
        task_type='federated_search',
        query='Manna',
        actor_user_id=actor_id,
        commit=False,
    )
    db_session.flush()
    return project, task


@pytest.mark.parametrize(
    ('scenario', 'detail'),
    [
        ('quarantined_project', 'Research project not found'),
        ('missing_question', 'Research question not found'),
        ('unlinked_question', 'Research question not found'),
        ('question_privacy_mismatch', 'Research question not found'),
    ],
)
def test_discover_rejects_ineligible_project_or_question_before_search(
    db_session, research_account, project_and_task, scenario, detail
):
    organization_id = UUID(research_account['organization']['id'])
    actor_id = UUID(research_account['user']['id'])
    project, task = project_and_task
    question_id = None
    if scenario == 'quarantined_project':
        project.privacy_state = 'quarantined'
    elif scenario == 'missing_question':
        question_id = uuid4()
    else:
        private = scenario == 'question_privacy_mismatch'
        question = ResearchQuestion(
            organization_id=organization_id,
            research_project_id=project.id if private else None,
            privacy_state='private' if private else 'shared',
            owner_user_id=actor_id if private else None,
            question_text='Does manna affect response?',
            subject='Manna',
        )
        db_session.add(question)
        db_session.flush()
        question_id = question.id
    db_session.flush()
    provider = RecordingProvider()

    with pytest.raises(HTTPException) as error:
        service.discover(
            db_session,
            organization_id=organization_id,
            actor_user_id=actor_id,
            research_task=task,
            query_text='Manna',
            mode='single',
            question_id=question_id,
            providers=[provider],
        )

    assert error.value.status_code == 404
    assert error.value.detail == detail
    assert provider.calls == []
    assert db_session.scalars(
        select(ResearchQuery).where(ResearchQuery.research_task_id == task.id)
    ).all() == []


def test_discover_reuses_existing_keyword_trace_for_same_task(
    client, db_session, research_account, project_and_task
):
    organization_id = UUID(research_account['organization']['id'])
    actor_id = UUID(research_account['user']['id'])
    headers = research_account['headers']
    response = client.post(
        '/api/v1/knowledge',
        headers=headers,
        json={'canonical_name': 'Manna', 'object_type': 'ingredient'},
    )
    assert response.is_success, response.text
    knowledge_id = UUID(response.json()['id'])
    response = client.post(
        f'/api/v1/knowledge/{knowledge_id}/keywords',
        headers=headers,
        json=[{'keyword': 'manna'}],
    )
    assert response.is_success, response.text
    keyword_id = db_session.execute(
        select(KnowledgeKeyword.id).where(
            KnowledgeKeyword.organization_id == organization_id,
            KnowledgeKeyword.knowledge_object_id == knowledge_id,
            KnowledgeKeyword.normalized == 'manna',
        )
    ).scalar_one()

    project, task = project_and_task
    question = ResearchQuestion(
        organization_id=organization_id,
        research_project_id=project.id,
        privacy_state='shared',
        question_text='Does manna affect response?',
        subject='Manna',
    )
    db_session.add(question)
    db_session.flush()
    initial_status = task.status
    trace_query = select(KeywordTrace).where(
        KeywordTrace.organization_id == organization_id,
        KeywordTrace.keyword_id == keyword_id,
        KeywordTrace.research_task_id == task.id,
    )
    first_provider = RecordingProvider([
        ScholarlyRecord(provider='crossref', external_id='manna-initial',
                        title='Manna response in a controlled trial', doi='10.5555/manna-initial'),
    ])
    second_provider = RecordingProvider([
        ScholarlyRecord(provider='crossref', external_id='manna-followup',
                        title='Observational follow-up on manna', doi='10.5555/manna-followup'),
    ])
    discovery_args = dict(
        organization_id=organization_id,
        actor_user_id=actor_id,
        research_task=task,
        mode='single',
        keyword_ids=[keyword_id],
        question_id=question.id,
        limit=5,
    )

    first = service.discover(
        db_session, query_text='Manna response', providers=[first_provider], **discovery_args
    )
    db_session.flush()
    trace = db_session.execute(trace_query).scalar_one()
    original_trace_id = trace.id
    original_source_id = trace.source_id
    assert trace.stage == 'source'
    assert first['source_ids'] == [str(original_source_id)]

    second = service.discover(
        db_session, query_text='Manna follow-up', providers=[second_provider], **discovery_args
    )
    db_session.flush()
    retained_trace = db_session.execute(trace_query).scalar_one()
    db_session.refresh(retained_trace)
    assert retained_trace.id == original_trace_id
    assert retained_trace.source_id == original_source_id
    assert retained_trace.stage == 'source'
    assert second['new_sources'] == 1
    assert len(second['source_ids']) == 1
    assert str(original_source_id) not in second['source_ids']
    assert first_provider.calls == [('Manna response', 5)]
    assert second_provider.calls == [('Manna follow-up', 5)]
    db_session.refresh(task)
    assert task.status == initial_status

    iterations = db_session.scalars(
        select(ResearchIteration)
        .where(
            ResearchIteration.organization_id == organization_id,
            ResearchIteration.research_question_id == question.id,
        )
        .order_by(ResearchIteration.iteration)
    ).all()
    assert [(row.iteration, str(row.research_query_id), row.new_sources) for row in iterations] == [
        (1, first['research_query_id'], 1),
        (2, second['research_query_id'], 1),
    ]
