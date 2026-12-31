from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.ai_execution import AIExecution
from app.models.enums import (
    AIExecutionStatus,
    AIOperationType,
    AIParentType,
    OrganizationStatus,
    VisibilityPlatform,
)
from app.models.organization import Organization
from app.models.visibility_project import VisibilityProject, VisibilityRun
from app.services.ai_execution_service import list_executions


@pytest.fixture
def execution_data(db_session):
    suffix = uuid4().hex
    organization = Organization(
        name=f'Execution filter tests {suffix}',
        slug=f'execution-filters-{suffix}',
        status=OrganizationStatus.ACTIVE,
    )
    db_session.add(organization)
    db_session.flush()

    project = VisibilityProject(
        organization_id=organization.id,
        name=f'Execution filter project {suffix}',
    )
    policy = AIRoutingPolicy(
        organization_id=organization.id,
        name=f'Execution filter policy {suffix}',
        mode='manual_single',
    )
    db_session.add_all([project, policy])
    db_session.flush()

    primary_run = VisibilityRun(
        organization_id=organization.id,
        project_id=project.id,
        platform=VisibilityPlatform.OTHER,
        provider_name='test-provider',
    )
    secondary_run = VisibilityRun(
        organization_id=organization.id,
        project_id=project.id,
        platform=VisibilityPlatform.OTHER,
        provider_name='other-provider',
    )
    job = AIJob(
        organization_id=organization.id,
        job_key=f'execution-filters-{suffix}',
        goal='Exercise execution list filters',
        policy_id=policy.id,
    )
    db_session.add_all([primary_run, secondary_run, job])
    db_session.flush()

    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = {}

    def add_execution(label, minute, *, provider, model, parent, status):
        started_at = base_time + timedelta(minutes=minute)
        execution = AIExecution(
            organization_id=organization.id,
            operation_type=AIOperationType.CHAT.value,
            provider=provider,
            model=model,
            status=status.value,
            started_at=started_at,
            completed_at=(
                started_at + timedelta(seconds=1)
                if status is AIExecutionStatus.FAILED
                else None
            ),
        )
        if isinstance(parent, VisibilityRun):
            execution.parent_type = AIParentType.VISIBILITY_RUN.value
            execution.visibility_run_id = parent.id
        else:
            execution.parent_type = AIParentType.AI_JOB.value
            execution.ai_job_id = parent.id
        db_session.add(execution)
        rows[label] = execution

    add_execution(
        'failed_run', 1, provider='test-provider', model='test-model',
        parent=primary_run, status=AIExecutionStatus.FAILED,
    )
    add_execution(
        'running_run', 2, provider='test-provider', model='other-model',
        parent=primary_run, status=AIExecutionStatus.RUNNING,
    )
    add_execution(
        'failed_job', 3, provider='other-provider', model='test-model',
        parent=job, status=AIExecutionStatus.FAILED,
    )
    add_execution(
        'other_run', 4, provider='other-provider', model='other-model',
        parent=secondary_run, status=AIExecutionStatus.RUNNING,
    )
    db_session.flush()

    # These non-chat rows are shared. The reader ID does not need a user row.
    return organization.id, uuid4(), primary_run.id, rows


@pytest.mark.parametrize(
    ('filters', 'expected'),
    [
        pytest.param({}, ('other_run', 'failed_job', 'running_run', 'failed_run'), id='unfiltered'),
        pytest.param({'status': 'failed'}, ('failed_job', 'failed_run'), id='status'),
        pytest.param({'provider': 'test-provider'}, ('running_run', 'failed_run'), id='provider'),
        pytest.param({'model': 'test-model'}, ('failed_job', 'failed_run'), id='model'),
        pytest.param(
            {'parent_type': 'visibility_run'},
            ('other_run', 'running_run', 'failed_run'),
            id='parent-type',
        ),
        pytest.param({'parent_type': 'ai_job'}, ('failed_job',), id='ai-job-parent'),
    ],
)
def test_list_executions_applies_each_filter(db_session, execution_data, filters, expected):
    organization_id, user_id, _, rows = execution_data

    items, total = list_executions(
        db_session, organization_id=organization_id, user_id=user_id,
        limit=10, offset=0, **filters,
    )

    assert [item.id for item in items] == [rows[label].id for label in expected]
    assert total == len(expected)


def test_list_executions_combines_filters_before_paginating(db_session, execution_data):
    organization_id, user_id, run_id, rows = execution_data

    items, total = list_executions(
        db_session, organization_id=organization_id, user_id=user_id,
        provider='test-provider', parent_type='visibility_run',
        visibility_run_id=run_id, limit=1, offset=1,
    )

    assert [item.id for item in items] == [rows['failed_run'].id]
    assert total == 2


def test_list_executions_combines_filters_with_no_matches(db_session, execution_data):
    organization_id, user_id, run_id, _ = execution_data

    items, total = list_executions(
        db_session, organization_id=organization_id, user_id=user_id,
        status='failed', provider='other-provider', model='test-model',
        parent_type='visibility_run', visibility_run_id=run_id, limit=10, offset=0,
    )

    assert items == []
    assert total == 0
