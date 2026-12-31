from uuid import UUID, uuid4

import pytest

from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.enums import AIExecutionStatus, AIOperationType, AIParentType
from app.services import ai_execution_service as executions
from tests.test_phase17_ai_execution import make_run


@pytest.fixture
def execution_counts_data(db_session, client, funded_register_org):
    owner = funded_register_org()
    other = funded_register_org()
    organization_id = UUID(owner['organization']['id'])
    user_id = UUID(owner['user']['id'])
    first_run = make_run(client, db_session, owner)
    second_run = make_run(client, db_session, owner)
    other_run = make_run(client, db_session, other)

    policy = AIRoutingPolicy(
        organization_id=organization_id,
        name='Execution counts policy',
        mode='manual_single',
    )
    db_session.add(policy)
    db_session.flush()
    shared_job = AIJob(
        organization_id=organization_id,
        policy_id=policy.id,
        job_key='execution-counts-shared',
        goal='Count shared execution telemetry',
        created_by_user_id=user_id,
    )
    chat_job = AIJob(
        organization_id=organization_id,
        policy_id=policy.id,
        job_key='execution-counts-chat',
        goal='Count owner-private execution telemetry',
        stage='chat',
        created_by_user_id=user_id,
    )
    db_session.add_all([shared_job, chat_job])
    db_session.flush()

    def start(parent, parent_type, *, provider='anthropic', model='model-a'):
        return executions.start_execution(
            db_session,
            organization_id=parent.organization_id,
            parent_type=parent_type,
            parent_id=parent.id,
            operation_type=AIOperationType.CHAT,
            provider=provider,
            model=model,
        )

    visibility = AIParentType.VISIBILITY_RUN
    start(first_run, visibility)
    start(first_run, visibility)
    succeeded = start(first_run, visibility, model='model-b')
    executions.finalize_success(
        db_session, succeeded, input_tokens=None, output_tokens=None, price=None,
    )
    failed = start(first_run, visibility, provider='openai')
    executions.finalize_failure(
        db_session, failed, status=AIExecutionStatus.FAILED,
        error_code='provider_error', error_message='Test failure',
    )
    start(second_run, visibility)
    start(other_run, visibility)
    start(shared_job, AIParentType.AI_JOB)
    private = start(chat_job, AIParentType.AI_JOB)
    executions.finalize_failure(
        db_session, private, status=AIExecutionStatus.TIMEOUT,
        error_code='timeout', error_message='Test timeout',
    )

    return organization_id, user_id, first_run.id


@pytest.mark.parametrize(
    ('filters', 'matching_statuses'),
    [
        pytest.param({}, {'running': 4, 'succeeded': 1, 'failed': 1, 'timeout': 1}, id='unfiltered'),
        pytest.param({'provider': 'anthropic'}, {'running': 4, 'succeeded': 1, 'timeout': 1}, id='provider'),
        pytest.param({'model': 'model-a'}, {'running': 4, 'failed': 1, 'timeout': 1}, id='model'),
        pytest.param({'parent_type': 'visibility_run'}, {'running': 3, 'succeeded': 1, 'failed': 1}, id='parent-type'),
        pytest.param({'first_run': True}, {'running': 2, 'succeeded': 1, 'failed': 1}, id='visibility-run'),
        pytest.param(
            {'provider': 'anthropic', 'model': 'model-a', 'parent_type': 'visibility_run', 'first_run': True},
            {'running': 2},
            id='all-filters-intersect',
        ),
        pytest.param({'provider': 'unmatched-provider'}, {}, id='no-matches'),
    ],
)
def test_counts_by_status_filters(db_session, execution_counts_data, filters, matching_statuses):
    organization_id, user_id, first_run_id = execution_counts_data
    query_filters = dict(filters)
    if query_filters.pop('first_run', False):
        query_filters['visibility_run_id'] = first_run_id

    expected = dict.fromkeys((status.value for status in AIExecutionStatus), 0)
    expected.update(matching_statuses)
    assert executions.counts_by_status(
        db_session, organization_id=organization_id, user_id=user_id, **query_filters,
    ) == expected


def test_counts_by_status_hides_chat_job_from_non_owner(db_session, execution_counts_data):
    organization_id, owner_id, _ = execution_counts_data
    expected = dict.fromkeys((status.value for status in AIExecutionStatus), 0)
    expected['running'] = 1
    assert executions.counts_by_status(
        db_session, organization_id=organization_id, user_id=uuid4(),
        parent_type=AIParentType.AI_JOB.value,
    ) == expected

    expected['timeout'] = 1
    assert executions.counts_by_status(
        db_session, organization_id=organization_id, user_id=owner_id,
        parent_type=AIParentType.AI_JOB.value,
    ) == expected
