"""Database regressions for AI job creation and KTP validation."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.integrations.memory import walrus
from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy, AIWorkingMemory
from app.models.knowledge_object import KnowledgeObject
from app.models.organization import Organization
from app.services.ai_job_service import create_job


@pytest.fixture
def job_scope(db_session, monkeypatch):
    monkeypatch.setattr(walrus, "mirror_write", lambda organization_id, item: False)
    organization = Organization(name="Job creation regression", slug=f"job-{uuid4().hex}")
    db_session.add(organization)
    db_session.flush()

    policy = AIRoutingPolicy(
        organization_id=organization.id, name="Regression policy", mode="manual_single"
    )
    knowledge_object = KnowledgeObject(
        organization_id=organization.id,
        canonical_name="Regression topic",
        slug="regression-topic",
        object_type="topic",
    )
    db_session.add_all([policy, knowledge_object])
    db_session.flush()
    return {
        "organization_id": organization.id,
        "policy_id": policy.id,
        "job_key": "source-extraction",
        "goal": "Extract findings from two sources",
        "stage": "extraction",
    }, knowledge_object.id


@pytest.mark.parametrize(
    ("with_knowledge_object", "dependent", "message"),
    [
        pytest.param(
            False,
            False,
            "a job with an output contract must name the knowledge object its findings belong to",
            id="contract-requires-knowledge-object",
        ),
        pytest.param(
            True,
            True,
            "KTP source-extraction items must be independent",
            id="ktp-rejects-valid-dependency",
        ),
    ],
)
def test_create_job_rejects_invalid_ktp_requests_without_writes(
    db_session, job_scope, with_knowledge_object, dependent, message
):
    scope, knowledge_object_id = job_scope
    items = [
        {"key": "first", "prompt": "Extract first source"},
        {"key": "second", "prompt": "Extract second source"},
    ]
    if dependent:
        items[1]["depends_on"] = ["first"]

    with pytest.raises(ValueError) as error:
        create_job(
            db_session,
            **scope,
            items=items,
            output_contract="ktp_v1",
            knowledge_object_id=knowledge_object_id if with_knowledge_object else None,
        )
    assert str(error.value) == message

    for model in (AIJob, AIJobItem, AIWorkingMemory):
        assert db_session.execute(
            select(model.id).where(model.organization_id == scope["organization_id"])
        ).scalar_one_or_none() is None


@pytest.mark.parametrize("output_contract", [None, "ktp_v1"], ids=["plain-dag", "independent-ktp"])
def test_create_job_persists_items_and_initial_state_once(db_session, job_scope, output_contract):
    scope, object_id = job_scope
    knowledge_object_id = object_id if output_contract else None
    dependencies = [] if output_contract else ["first"]
    items = [
        {"key": "first", "prompt": "Extract first source"},
        {"key": "second", "prompt": "Extract second source", "depends_on": dependencies},
    ]

    job, created = create_job(
        db_session,
        **scope,
        items=items,
        output_contract=output_contract,
        knowledge_object_id=knowledge_object_id,
    )
    assert created is True
    job_id = job.id

    retry_scope = {**scope, "goal": "Replacement goal"}
    repeated_job, created_again = create_job(
        db_session,
        **retry_scope,
        items=[{"key": "replacement", "prompt": "Replace the original work"}],
        output_contract=output_contract,
        knowledge_object_id=knowledge_object_id,
    )
    assert created_again is False
    assert repeated_job.id == job_id

    db_session.expire_all()
    stored_job = db_session.execute(
        select(AIJob).where(
            AIJob.organization_id == scope["organization_id"], AIJob.job_key == scope["job_key"]
        )
    ).scalar_one()
    assert stored_job.id == job_id
    assert stored_job.status == "queued"
    assert stored_job.goal == scope["goal"]
    assert stored_job.policy_id == scope["policy_id"]
    assert stored_job.output_contract == output_contract
    assert stored_job.knowledge_object_id == knowledge_object_id

    stored_items = db_session.scalars(
        select(AIJobItem).where(AIJobItem.job_id == job_id).order_by(AIJobItem.position)
    ).all()
    assert [
        (item.position, item.item_key, item.prompt, item.depends_on, item.status)
        for item in stored_items
    ] == [
        (0, "first", "Extract first source", [], "pending"),
        (1, "second", "Extract second source", dependencies, "pending"),
    ]

    state = db_session.execute(
        select(AIWorkingMemory).where(
            AIWorkingMemory.organization_id == scope["organization_id"],
            AIWorkingMemory.job_key == scope["job_key"],
            AIWorkingMemory.kind == "job_state",
        )
    ).scalar_one()
    assert state.stage == scope["stage"]
    assert state.content == {"status": "queued", "goal": scope["goal"], "total_items": 2}
