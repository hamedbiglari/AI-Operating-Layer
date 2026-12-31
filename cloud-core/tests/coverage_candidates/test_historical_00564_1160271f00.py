"""Database regressions for execution failure finalization and list filters."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.ai.pricing import ModelPrice
from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.ai_execution import AIExecution
from app.models.enums import AIExecutionStatus, AIOperationType, AIParentType, VisibilityPlatform
from app.models.organization import Organization
from app.models.visibility_project import VisibilityProject, VisibilityRun
from app.services import ai_execution_service as executions


@pytest.fixture
def visibility_runs(db_session):
    name = f"execution-regression-{uuid4().hex}"
    organization = Organization(name=name, slug=name)
    db_session.add(organization)
    db_session.flush()

    project = VisibilityProject(organization_id=organization.id, name=name)
    db_session.add(project)
    db_session.flush()

    # Distinct runs can share a project. Only one project is inserted for this name.
    runs = tuple(
        VisibilityRun(
            organization_id=organization.id,
            project_id=project.id,
            platform=VisibilityPlatform.OTHER,
            provider_name=provider,
        )
        for provider in ("test-provider", "other-provider")
    )
    db_session.add_all(runs)
    db_session.flush()
    return runs


def start_visibility_execution(db_session, run, *, provider="test-provider", model="test-model"):
    return executions.start_execution(
        db_session,
        organization_id=run.organization_id,
        parent_type=AIParentType.VISIBILITY_RUN,
        parent_id=run.id,
        operation_type=AIOperationType.CHAT,
        provider=provider,
        model=model,
    )


@pytest.mark.parametrize("status", [AIExecutionStatus.RUNNING, AIExecutionStatus.SUCCEEDED])
def test_finalize_failure_rejects_nonfailure_status_without_changing_row(
    db_session, visibility_runs, status
):
    execution = start_visibility_execution(db_session, visibility_runs[0])
    execution_id = execution.id
    started_at = execution.started_at

    with pytest.raises(ValueError, match=r"^a failure must have a failure status$"):
        executions.finalize_failure(
            db_session,
            execution,
            status=status,
            error_code="provider_error",
            error_message="provider rejected the request",
            input_tokens=7,
            output_tokens=3,
            provider_request_id="request-rejected-status",
        )

    assert execution not in db_session.dirty
    db_session.expunge(execution)
    stored = db_session.get(AIExecution, execution_id)
    assert stored is not None
    assert stored.status == AIExecutionStatus.RUNNING.value
    assert stored.started_at == started_at
    assert stored.completed_at is None
    assert stored.duration_ms is None
    assert stored.error_code is None
    assert stored.error_message is None
    assert stored.stop_reason is None
    assert stored.input_tokens is None
    assert stored.output_tokens is None
    assert stored.provider_request_id is None


@pytest.mark.parametrize(
    ("status", "error_code", "stop_reason", "output_tokens", "total_tokens", "estimate", "currency"),
    [
        pytest.param(
            AIExecutionStatus.TIMEOUT, "timeout", "PROVIDER_TIMEOUT", 3, 10,
            Decimal("0.000029"), "USD", id="known-error-with-complete-usage",
        ),
        pytest.param(
            AIExecutionStatus.FAILED, "unmapped_test_error", "UNKNOWN", None, None,
            None, None, id="unknown-error-with-partial-usage",
        ),
    ],
)
def test_finalize_failure_persists_terminal_outcome(
    db_session, visibility_runs, status, error_code, stop_reason, output_tokens,
    total_tokens, estimate, currency
):
    run = visibility_runs[0]
    execution = start_visibility_execution(db_session, run)
    execution_id = execution.id
    error_message = "provider failure detail " * 24

    finalized = executions.finalize_failure(
        db_session,
        execution,
        status=status,
        error_code=error_code,
        error_message=error_message,
        input_tokens=7,
        output_tokens=output_tokens,
        price=ModelPrice(input_per_mtok=Decimal("2"), output_per_mtok=Decimal("5"), currency="USD"),
        provider_request_id="request-failure",
    )

    assert finalized.id == execution_id
    assert finalized.status == status.value
    db_session.expunge(finalized)
    stored = db_session.get(AIExecution, execution_id)
    assert stored is not None
    assert stored.visibility_run_id == run.id
    assert stored.status == status.value
    assert stored.completed_at is not None
    assert stored.completed_at >= stored.started_at
    assert stored.duration_ms >= 0
    assert stored.error_code == error_code
    assert stored.error_message == error_message[:500]
    assert stored.stop_reason == stop_reason
    assert (stored.input_tokens, stored.output_tokens, stored.total_tokens) == (7, output_tokens, total_tokens)
    assert stored.estimated_provider_cost == estimate
    assert stored.actual_provider_cost is None
    assert stored.currency == currency
    assert stored.provider_request_id == "request-failure"
    assert stored.model_version is None


@pytest.fixture
def listed_executions(db_session, visibility_runs):
    first_run, second_run = visibility_runs
    failed = start_visibility_execution(db_session, first_run)
    executions.finalize_failure(
        db_session, failed, status=AIExecutionStatus.FAILED,
        error_code="provider_error", error_message="provider failed",
    )
    same_run = start_visibility_execution(
        db_session, first_run, provider="other-provider", model="other-model",
    )
    other_run = start_visibility_execution(db_session, second_run, provider="other-provider")

    policy = AIRoutingPolicy(
        organization_id=first_run.organization_id, name="execution-filter-policy", mode="manual_single",
    )
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=first_run.organization_id, policy_id=policy.id,
        job_key="execution-filter-job", goal="Exercise execution listing with an AI job parent",
    )
    db_session.add(job)
    db_session.flush()
    job_execution = executions.start_execution(
        db_session,
        organization_id=first_run.organization_id,
        parent_type=AIParentType.AI_JOB,
        parent_id=job.id,
        operation_type=AIOperationType.CHAT,
        provider="test-provider",
        model="other-model",
    )
    return {
        "failed": failed,
        "same_run": same_run,
        "other_run": other_run,
        "job": job_execution,
    }


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("status", "failed", ("failed",)),
        ("provider", "test-provider", ("failed", "job")),
        ("model", "test-model", ("failed", "other_run")),
        ("parent_type", "visibility_run", ("failed", "same_run", "other_run")),
        ("visibility_run_id", None, ("failed", "same_run")),
    ],
)
def test_list_executions_applies_each_filter(db_session, listed_executions, field, value, expected):
    failed = listed_executions["failed"]
    if field == "visibility_run_id":
        value = failed.visibility_run_id

    rows, total = executions.list_executions(
        db_session, organization_id=failed.organization_id, user_id=uuid4(),
        limit=10, offset=0, **{field: value},
    )

    assert total == len(expected)
    assert len(rows) == total
    assert {row.id for row in rows} == {listed_executions[key].id for key in expected}
