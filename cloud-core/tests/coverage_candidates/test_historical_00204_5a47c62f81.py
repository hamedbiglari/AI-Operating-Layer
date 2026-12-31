"""Database regressions for execution creation and retry validation."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.ai_execution import AIExecution
from app.models.enums import (
    AIAttemptReason,
    AIExecutionStatus,
    AIOperationType,
    AIParentType,
    VisibilityPlatform,
)
from app.models.organization import Organization
from app.models.visibility_project import VisibilityProject, VisibilityRun
from app.services import ai_execution_service as service


@pytest.fixture
def make_visibility_runs(db_session):
    def make_runs():
        suffix = uuid4().hex
        organization = Organization(name=f"Execution regression {suffix}", slug=f"exec-{suffix}")
        db_session.add(organization)
        db_session.flush()

        project = VisibilityProject(
            organization_id=organization.id,
            name=f"Execution project {suffix}",
        )
        db_session.add(project)
        db_session.flush()

        runs = tuple(
            VisibilityRun(
                organization_id=organization.id,
                project_id=project.id,
                platform=VisibilityPlatform.OTHER,
                provider_name="test-provider",
            )
            for _ in range(2)
        )
        db_session.add_all(runs)
        db_session.flush()
        return runs

    return make_runs


def start_for_run(db, run, *, provider="test-provider", model="test-model", **chain):
    return service.start_execution(
        db,
        organization_id=run.organization_id,
        parent_type=AIParentType.VISIBILITY_RUN,
        parent_id=run.id,
        operation_type=AIOperationType.CHAT,
        provider=provider,
        model=model,
        **chain,
    )


def fail_execution(db, execution):
    return service.finalize_failure(
        db,
        execution,
        status=AIExecutionStatus.FAILED,
        error_code="timeout",
        error_message="Test call timed out",
    )


def execution_ids(db, run):
    return set(db.scalars(select(AIExecution.id).where(
        AIExecution.organization_id == run.organization_id,
    )))


@pytest.mark.parametrize(
    "with_previous",
    [pytest.param(True, id="missing-attempt-reason"), pytest.param(False, id="missing-previous")],
)
def test_start_execution_requires_both_retry_arguments(db_session, make_visibility_runs, with_previous):
    run, _ = make_visibility_runs()
    previous = fail_execution(db_session, start_for_run(db_session, run))
    chain = {"previous": previous} if with_previous else {"attempt_reason": AIAttemptReason.RETRY}

    with pytest.raises(service.InvalidExecutionChain, match="previous execution and attempt_reason must be given together"):
        start_for_run(db_session, run, **chain)

    assert execution_ids(db_session, run) == {previous.id}


def test_start_execution_rejects_retry_of_running_execution(db_session, make_visibility_runs):
    run, _ = make_visibility_runs()
    previous = start_for_run(db_session, run)

    with pytest.raises(service.InvalidExecutionChain, match="only a terminal execution can be retried"):
        start_for_run(db_session, run, previous=previous, attempt_reason=AIAttemptReason.RETRY)

    assert execution_ids(db_session, run) == {previous.id}
    db_session.refresh(previous)
    assert previous.status == AIExecutionStatus.RUNNING.value


def test_start_execution_rejects_retry_under_another_run(db_session, make_visibility_runs):
    original_run, other_run = make_visibility_runs()
    previous = fail_execution(db_session, start_for_run(db_session, original_run))

    with pytest.raises(service.InvalidExecutionChain, match="a retry must stay under the same business parent"):
        start_for_run(db_session, other_run, previous=previous, attempt_reason=AIAttemptReason.RETRY)

    assert execution_ids(db_session, original_run) == {previous.id}
    db_session.refresh(previous)
    assert previous.visibility_run_id == original_run.id
    assert previous.status == AIExecutionStatus.FAILED.value


def test_start_execution_persists_retry_as_new_running_row(db_session, make_visibility_runs):
    run, _ = make_visibility_runs()
    previous = fail_execution(db_session, start_for_run(db_session, run))
    retry = start_for_run(db_session, run, previous=previous, attempt_reason=AIAttemptReason.RETRY)
    previous_id, retry_id = previous.id, retry.id

    assert retry_id != previous_id
    assert execution_ids(db_session, run) == {previous_id, retry_id}
    db_session.expunge_all()
    persisted_retry = db_session.get(AIExecution, retry_id)
    persisted_previous = db_session.get(AIExecution, previous_id)

    assert persisted_retry.status == AIExecutionStatus.RUNNING.value
    assert persisted_retry.completed_at is None
    assert persisted_retry.previous_execution_id == previous_id
    assert persisted_retry.attempt_reason == AIAttemptReason.RETRY.value
    assert persisted_retry.visibility_run_id == run.id
    assert persisted_previous.status == AIExecutionStatus.FAILED.value
    assert persisted_previous.previous_execution_id is None


@pytest.mark.parametrize(
    ("filter_name", "value", "expected_indexes"),
    [
        ("status", "failed", (0,)),
        ("provider", "test-provider", (0, 1)),
        ("model", "test-model", (0, 2)),
        ("parent_type", "visibility_run", (0, 1, 2)),
        ("parent_type", "ai_job", ()),
        ("visibility_run_id", None, (1,)),
    ],
)
def test_list_executions_applies_each_filter(
    db_session, make_visibility_runs, filter_name, value, expected_indexes,
):
    first_run, second_run = make_visibility_runs()
    foreign_run, _ = make_visibility_runs()
    executions = (
        fail_execution(db_session, start_for_run(db_session, first_run)),
        start_for_run(db_session, second_run, model="other-model"),
        start_for_run(db_session, first_run, provider="other-provider"),
    )
    fail_execution(db_session, start_for_run(db_session, foreign_run))
    if filter_name == "visibility_run_id":
        value = second_run.id

    rows, total = service.list_executions(
        db_session,
        organization_id=first_run.organization_id,
        user_id=uuid4(),
        limit=10,
        offset=0,
        **{filter_name: value},
    )

    assert total == len(rows) == len(expected_indexes)
    assert {row.id for row in rows} == {executions[index].id for index in expected_indexes}
