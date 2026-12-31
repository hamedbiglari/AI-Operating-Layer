"""Database regressions for workspace command recovery (ADR-125, §50)."""

from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.ai_center import AIJob, AIProviderAccount
from app.models.synthesis import SynthesisRun
from app.services import synthesis_service
from app.services import workspace_service as workspace
from tests.test_v4_context_synthesis import (
    Echo,
    _adapters,
    _policy,
    _topic_with_claims,
    cred_key,  # noqa: F401 - imported pytest fixture
)


def _create_command(db, org, text, **kwargs):
    return workspace.create(
        db,
        organization_id=UUID(org['organization']['id']),
        user_id=UUID(org['user']['id']),
        text=text,
        **kwargs,
    )


@pytest.fixture
def command(db_session, register_org):
    return _create_command(db_session, register_org(), 'Continue the previous task')


def _attach_run(db, command, status, failure_reason=None):
    version = workspace.start(db, command)
    run = SynthesisRun(
        organization_id=command.organization_id,
        created_by_user_id=command.user_id,
        task=version.text,
        prompt_version='test-checkpoint',
        status=status,
        failure_reason=failure_reason,
        ai_job_keys=[],
    )
    db.add(run)
    db.flush()
    version.synthesis_run_id = run.id
    db.commit()
    return version, run


@pytest.mark.parametrize('state', ['queued', 'running'])
def test_resume_executes_interrupted_version_without_a_synthesis_run(db_session, command, state):
    version = workspace.start(db_session, command)
    command.state = version.execution_state = state
    db_session.commit()
    draft = workspace.save_draft(db_session, command, text='A new draft', base_revision=None)
    assert draft.version == 2
    assert version.synthesis_run_id is None

    outcome = workspace.resume(db_session, command)

    db_session.refresh(command)
    db_session.refresh(version)
    db_session.refresh(draft)
    assert outcome == {'command_id': str(command.id), 'version': 1, 'state': 'completed'}
    assert command.state == version.execution_state == 'completed'
    assert version.result['resumed'] is None
    assert version.finished_at is not None
    assert command.current_version == 2
    assert command.last_executed_version == 1
    assert draft.execution_state == 'draft'
    assert draft.executed_at is None


@pytest.mark.parametrize('state', ['draft', 'queued'])
def test_resume_rejects_version_that_never_started(db_session, command, state):
    version = workspace.get_version(db_session, command)
    command.state = version.execution_state = state
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        workspace.resume(db_session, command)

    assert exc.value.status_code == 409
    assert exc.value.detail == 'Nothing to resume: this command has no unfinished model work.'
    db_session.refresh(command)
    db_session.refresh(version)
    assert command.state == version.execution_state == state
    assert version.executed_at is None
    assert version.result is None


@pytest.mark.parametrize('status', ['completed', 'completed_with_gaps', 'cancelled', 'failed'])
def test_resume_synchronizes_terminal_run(db_session, command, status):
    failure = 'The synthesis failed before producing a result.' if status == 'failed' else None
    version, run = _attach_run(db_session, command, status, failure)

    outcome = workspace.resume(db_session, command)

    for row in (command, version, run):
        db_session.refresh(row)
    assert outcome == {'command_id': str(command.id), 'version': version.version, 'state': status}
    assert command.state == version.execution_state == run.status == status
    assert version.result['id'] == str(run.id)
    assert version.result['status'] == status
    assert command.error == version.error == failure
    assert version.finished_at is not None
    assert version.cost['estimated'] == 0
    assert version.cost['executions_with_unknown_cost'] == 0


def test_resume_rejects_run_blocked_before_creating_a_job(db_session, command):
    failure = 'Budget insufficient for the first model call.'
    version, run = _attach_run(db_session, command, 'blocked', failure)
    command.state = version.execution_state = 'blocked'
    command.error = version.error = failure
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        workspace.resume(db_session, command)

    assert exc.value.status_code == 409
    assert exc.value.detail == (
        'This run was blocked before any model call (budget or scope); edit and run again.'
    )
    for row in (command, version, run):
        db_session.refresh(row)
    assert command.state == version.execution_state == run.status == 'blocked'
    assert command.error == version.error == run.failure_reason == failure
    assert run.ai_job_keys == []


@pytest.mark.parametrize('job_status', ['blocked', 'paused', 'queued'])
def test_execute_and_resume_synthesis_across_a_provider_stop(
    client, db_session, funded_register_org, monkeypatch, job_status,
):
    org = funded_register_org()
    policy, account = _policy(client, org['headers'])
    topic, _ = _topic_with_claims(client, org['headers'], db_session, n=3, contested=0)
    cmd = _create_command(
        db_session, org, 'Summarise composition', knowledge_object_id=UUID(topic['id']),
    )
    workspace.save_draft(
        db_session, cmd, text='Summarise composition', base_revision=None,
        intent='synthesis', scope={'terms': ['compound']}, model_config={'policy_id': policy['id']},
        budget={'context_tokens': 24000, 'max_output_tokens': 400},
    )
    planned = workspace.plan(db_session, cmd).plan['synthesis_plan']
    assert planned['units'] == 3, planned
    assert planned['packs'] == 1, planned
    assert planned['feasible'] is True, planned
    version = workspace.start(db_session, cmd)

    refusing_provider = Echo(fail_status=429)
    real_advance = synthesis_service.advance

    def advance_with_rate_limit(db, run):
        assert run.ai_job_keys, run.failure_reason
        return real_advance(db, run, adapters=_adapters(db, account, refusing_provider))

    monkeypatch.setattr(synthesis_service, 'advance', advance_with_rate_limit)
    outcome = workspace.execute(db_session, command_id=cmd.id, version=version.version)
    db_session.refresh(version)
    assert outcome['state'] == 'blocked', version.error
    assert refusing_provider.calls >= 1
    assert version.synthesis_run_id is not None
    run = db_session.get(SynthesisRun, version.synthesis_run_id)
    assert run.status == 'blocked' and run.failure_reason
    checkpoint_keys = list(run.ai_job_keys)
    assert len(checkpoint_keys) == 1, run.failure_reason
    job_key, = checkpoint_keys
    job = db_session.execute(
        select(AIJob).where(AIJob.organization_id == run.organization_id, AIJob.job_key == job_key)
    ).scalar_one()
    assert job.status == 'blocked'

    provider_account = db_session.get(AIProviderAccount, UUID(account['id']))
    provider_account.health_status = 'healthy'
    provider_account.unavailable_until = None
    job.status = job_status
    db_session.commit()
    recovered_provider = Echo()

    def advance_with_recovered_provider(db, resumed_run):
        for row in (job, cmd, version, resumed_run):
            db.refresh(row)
        assert resumed_run.id == run.id
        assert resumed_run.status == job.status == 'queued'
        assert resumed_run.failure_reason is None
        assert cmd.state == version.execution_state == 'running'
        return real_advance(db, resumed_run, adapters=_adapters(db, account, recovered_provider))

    monkeypatch.setattr(synthesis_service, 'advance', advance_with_recovered_provider)
    outcome = workspace.resume(db_session, cmd)

    for row in (cmd, version, run, job):
        db_session.refresh(row)
    assert outcome == {'command_id': str(cmd.id), 'version': version.version, 'state': 'completed'}
    assert cmd.state == version.execution_state == run.status == job.status == 'completed'
    assert cmd.error is None and version.error is None and run.failure_reason is None
    assert recovered_provider.calls == 1
    assert version.synthesis_run_id == run.id
    assert run.ai_job_keys == checkpoint_keys
    assert version.result['id'] == str(run.id)
    assert version.result['coverage']['represented'] == 3
    assert version.result['coverage']['omitted'] == 0
    assert version.result['coverage']['pending'] == 0
