"""Database regressions for federated question creation and follow-up search."""

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.enums import GapType, ResearchTaskStatus
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.research_dependency import ResearchIteration
from app.models.research_federation import ResearchQuery, ResearchQuestion
from app.models.research_project import ResearchProject
from app.models.research_task import ResearchTask
from app.models.user import User
from app.services.federated_research_service import create_question, find_more


class RecordingProvider:
    name = "pubmed"

    def __init__(self):
        self.queries = []

    def search(self, query, *, limit):
        self.queries.append(query)
        return []


@pytest.fixture
def research_scope(register_org):
    org = register_org()
    return {
        "organization_id": UUID(org["organization"]["id"]),
        "actor": UUID(org["user"]["id"]),
    }


@pytest.fixture
def manna_object(db_session, research_scope):
    knowledge_object = KnowledgeObject(
        organization_id=research_scope["organization_id"],
        canonical_name="Manna",
        slug="manna",
        object_type="ingredient",
    )
    db_session.add(knowledge_object)
    db_session.flush()
    return knowledge_object


@pytest.fixture
def make_gap(db_session, manna_object):
    def create(*, privacy_state, owner_user_id=None):
        gap = KnowledgeGap(
            organization_id=manna_object.organization_id,
            knowledge_object_id=manna_object.id,
            gap_type=GapType.EVIDENCE_GAP,
            description="Clinical evidence for response to Manna",
            privacy_state=privacy_state,
            owner_user_id=owner_user_id,
        )
        db_session.add(gap)
        db_session.flush()
        return gap

    return create


def assert_rejected(db_session, research_scope, detail, **question_args):
    provider = RecordingProvider()
    with pytest.raises(HTTPException) as error:
        create_question(
            db_session, **research_scope, subject="Manna", providers=[provider],
            **question_args,
        )

    assert error.value.status_code == 404
    assert error.value.detail == detail
    assert provider.queries == []
    for model in (ResearchQuestion, ResearchProject, ResearchTask, ResearchQuery):
        assert db_session.scalar(select(model.id).where(
            model.organization_id == research_scope["organization_id"],
        ).limit(1)) is None


def test_create_question_rejects_an_explicit_owner_other_than_actor(
    db_session, research_scope,
):
    assert_rejected(
        db_session, research_scope, "Research question not found",
        knowledge_object_id=None, owner_user_id=uuid4(),
    )


@pytest.mark.parametrize("gap_case", ["missing", "quarantined", "owned_by_teammate"])
def test_create_question_rejects_unavailable_gap(
    db_session, research_scope, manna_object, make_gap, gap_case,
):
    if gap_case == "missing":
        gap_id = uuid4()
    elif gap_case == "quarantined":
        gap_id = make_gap(privacy_state="quarantined").id
    else:
        teammate = User(
            organization_id=research_scope["organization_id"],
            email="research-teammate@example.dev",
            name="Research teammate",
        )
        db_session.add(teammate)
        db_session.flush()
        gap_id = make_gap(privacy_state="private", owner_user_id=teammate.id).id

    assert_rejected(
        db_session, research_scope, "Knowledge gap not found",
        knowledge_object_id=manna_object.id, knowledge_gap_id=gap_id,
    )


@pytest.mark.parametrize("object_case", ["missing", "other_tenant"])
def test_create_question_rejects_unavailable_knowledge_object(
    db_session, research_scope, register_org, object_case,
):
    object_id = uuid4()
    if object_case == "other_tenant":
        other_org = register_org()
        foreign_object = KnowledgeObject(
            organization_id=UUID(other_org["organization"]["id"]),
            canonical_name="Foreign Manna",
            slug="foreign-manna",
            object_type="ingredient",
        )
        db_session.add(foreign_object)
        db_session.flush()
        object_id = foreign_object.id

    assert_rejected(
        db_session, research_scope, "Knowledge object not found.",
        knowledge_object_id=object_id,
    )


def test_create_question_inherits_private_gap_ownership(
    db_session, research_scope, manna_object, make_gap,
):
    owner_id = research_scope["actor"]
    gap = make_gap(privacy_state="private", owner_user_id=owner_id)
    provider = RecordingProvider()
    result = create_question(
        db_session, **research_scope, knowledge_object_id=manna_object.id,
        knowledge_gap_id=gap.id, subject="Manna", mode="gap_driven",
        providers=[provider],
    )

    db_session.expire_all()
    question = db_session.get(ResearchQuestion, UUID(result["research_question_id"]))
    project = db_session.get(ResearchProject, UUID(result["research_project_id"]))
    route = result["routes"]["direct_subject"]
    task = db_session.get(ResearchTask, UUID(route["research_task_id"]))
    assert result["mode"] == "gap_driven"
    assert question.knowledge_object_id == manna_object.id
    assert question.research_project_id == task.research_project_id == project.id
    assert project.knowledge_gap_id == gap.id
    assert question.privacy_state == project.privacy_state == "private"
    assert question.owner_user_id == project.owner_user_id == owner_id
    assert task.status == ResearchTaskStatus.COMPLETED
    assert provider.queries == ["Manna"]


def test_find_more_broadens_search_and_records_another_iteration(
    db_session, research_scope,
):
    provider = RecordingProvider()
    result = create_question(
        db_session, **research_scope, knowledge_object_id=None, subject="Manna",
        outcome="response", population="adult", providers=[provider],
    )
    question_id = UUID(result["research_question_id"])
    initial = result["routes"]["direct_subject"]
    follow_up = find_more(
        db_session, **research_scope, question_id=question_id,
        route="direct_subject", extra_terms=["Persian manna"], providers=[provider],
    )

    assert initial["query"] == "Manna AND response AND adult"
    assert follow_up["query"] == '(Manna OR "Persian manna") AND response'
    assert provider.queries == [initial["query"], follow_up["query"]]
    assert follow_up["research_task_id"] != initial["research_task_id"]

    rows = db_session.execute(
        select(ResearchIteration.iteration, ResearchQuery.id, ResearchQuery.query_text)
        .join(ResearchQuery, ResearchQuery.id == ResearchIteration.research_query_id)
        .where(
            ResearchIteration.research_question_id == question_id,
            ResearchIteration.route == "direct_subject",
        )
        .order_by(ResearchIteration.iteration)
    ).all()
    assert rows == [
        (1, UUID(initial["research_query_id"]), initial["query"]),
        (2, UUID(follow_up["research_query_id"]), follow_up["query"]),
    ]
