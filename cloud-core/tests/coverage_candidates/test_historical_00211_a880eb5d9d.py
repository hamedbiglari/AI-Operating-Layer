from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.research_dependency import ResearchIteration
from app.models.research_federation import ResearchQuery, ResearchQuestion
from app.services import federated_research_service as service


class RecordingProvider:
    name = 'crossref'

    def __init__(self):
        self.queries = []

    def search(self, query, *, limit):
        self.queries.append(query)
        return []


@pytest.fixture
def research_scope(funded_register_org):
    registration = funded_register_org()
    return {
        'organization_id': UUID(registration['organization']['id']),
        'actor': UUID(registration['user']['id']),
    }


@pytest.fixture
def provider():
    return RecordingProvider()


@pytest.fixture
def active_question(db_session, research_scope, provider):
    result = service.create_question(
        db_session,
        **research_scope,
        knowledge_object_id=None,
        subject='Manna',
        outcome='response',
        population='adult',
        providers=[provider],
    )
    return result


def test_find_more_broadens_search_and_records_another_iteration(
    db_session, research_scope, provider, active_question
):
    question_id = UUID(active_question['research_question_id'])
    initial = active_question['routes']['direct_subject']
    assert initial['query'] == 'Manna AND response AND adult'

    result = service.find_more(
        db_session,
        **research_scope,
        question_id=question_id,
        route='direct_subject',
        extra_terms=['Persian manna', '  '],
        providers=[provider],
    )

    expected_query = '(Manna OR "Persian manna") AND response'
    assert result['query'] == expected_query
    assert provider.queries == [initial['query'], expected_query]
    assert result['research_task_id'] != initial['research_task_id']
    query = db_session.get(ResearchQuery, UUID(result['research_query_id']))
    assert query.research_question_id == question_id
    assert query.query_text == expected_query
    iterations = db_session.scalars(
        select(ResearchIteration)
        .where(ResearchIteration.research_question_id == question_id)
        .order_by(ResearchIteration.iteration)
    ).all()
    assert [(row.iteration, row.route, str(row.research_query_id)) for row in iterations] == [
        (1, 'direct_subject', initial['research_query_id']),
        (2, 'direct_subject', result['research_query_id']),
    ]
    assert iterations[1].providers_ok == 1


def test_find_more_hides_private_question_from_nonowner(
    db_session, research_scope, provider
):
    question = ResearchQuestion(
        organization_id=research_scope['organization_id'],
        owner_user_id=research_scope['actor'],
        privacy_state='private',
        question_text='Does manna affect response?',
        subject='Manna',
    )
    db_session.add(question)
    db_session.flush()

    with pytest.raises(HTTPException) as error:
        service.find_more(
            db_session,
            organization_id=research_scope['organization_id'],
            actor=uuid4(),
            question_id=question.id,
            route='direct_subject',
            extra_terms=None,
            providers=[provider],
        )

    assert error.value.status_code == 404
    assert error.value.detail == 'Research question not found'
    assert provider.queries == []


def test_find_more_rejects_readable_question_without_project(
    db_session, research_scope, provider
):
    question = ResearchQuestion(
        organization_id=research_scope['organization_id'],
        privacy_state='shared',
        question_text='Does manna affect response?',
        subject='Manna',
    )
    db_session.add(question)
    db_session.flush()

    with pytest.raises(HTTPException) as error:
        service.find_more(
            db_session,
            **research_scope,
            question_id=question.id,
            route='direct_subject',
            extra_terms=None,
            providers=[provider],
        )

    assert error.value.status_code == 409
    assert error.value.detail == 'Research question has no active project'
    assert provider.queries == []


@pytest.mark.parametrize(
    ('route', 'detail'),
    [
        ('unknown', 'Unknown route for this question.'),
        ('indirect_taxonomic', 'This question has nothing to search on the indirect taxonomic route.'),
    ],
)
def test_find_more_rejects_invalid_or_unavailable_route(
    db_session, research_scope, provider, active_question, route, detail
):
    question_id = UUID(active_question['research_question_id'])
    initial_query = active_question['routes']['direct_subject']['query']

    with pytest.raises(HTTPException) as error:
        service.find_more(
            db_session,
            **research_scope,
            question_id=question_id,
            route=route,
            extra_terms=None,
            providers=[provider],
        )

    assert error.value.status_code == 422
    assert error.value.detail == detail
    assert provider.queries == [initial_query]
    saved_query_ids = db_session.scalars(
        select(ResearchQuery.id).where(ResearchQuery.research_question_id == question_id)
    ).all()
    assert saved_query_ids == [UUID(active_question['routes']['direct_subject']['research_query_id'])]
