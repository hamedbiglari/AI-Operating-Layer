"""Database regressions for cancelling persistent workspace commands."""

from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.integrations.memory import walrus
from app.models.ai_center import AIJob, AIRoutingPolicy, AIWorkingMemory
from app.models.synthesis import SynthesisRun
from app.models.workspace import WorkspaceCommand, WorkspaceCommandVersion
from app.services.workspace_service import cancel


@pytest.fixture
def owner(register_org):
    registration = register_org()
    return UUID(registration['organization']['id']), UUID(registration['user']['id'])


def _command(db, owner, *, state, run=None, newer_draft=False):
    org_id, user_id = owner
    command = WorkspaceCommand(
        organization_id=org_id,
        user_id=user_id,
        state=state,
        current_version=2 if newer_draft else 1,
        last_executed_version=1 if newer_draft else None,
    )
    db.add(command)
    db.flush()
    version = WorkspaceCommandVersion(
        organization_id=org_id,
        command_id=command.id,
        version=1,
        execution_state=state,
        synthesis_run_id=run.id if run is not None else None,
        result={'summary': 'Saved checkpoint'},
    )
    db.add(version)
    if newer_draft:
        db.add(WorkspaceCommandVersion(
            organization_id=org_id,
            command_id=command.id,
            version=2,
            text='A newer draft',
        ))
    db.commit()
    return command, version


def _run(db, owner, *, status, keys):
    org_id, user_id = owner
    run = SynthesisRun(
        organization_id=org_id,
        created_by_user_id=user_id,
        task='Summarize the selected evidence',
        prompt_version='test-v1',
        status=status,
        failure_reason='Saved synthesis error' if status == 'failed' else None,
        ai_job_keys=keys,
    )
    db.add(run)
    db.flush()
    return run


def test_cancel_stops_active_synthesis_jobs_and_preserves_a_newer_draft(
    db_session, owner, register_org, monkeypatch
):
    monkeypatch.setattr(walrus, 'mirror_write', lambda organization_id, item: False)
    org_id, _ = owner
    other_org_id = UUID(register_org()['organization']['id'])
    policy = AIRoutingPolicy(organization_id=org_id, name='Workspace policy', mode='manual_single')
    other_policy = AIRoutingPolicy(
        organization_id=other_org_id, name='Workspace policy', mode='manual_single'
    )
    db_session.add_all([policy, other_policy])
    db_session.flush()

    expected = {
        'running': 'cancel_requested',
        'queued': 'cancelled',
        'completed': 'completed',
        'completed_with_failures': 'completed_with_failures',
        'cancelled': 'cancelled',
    }
    jobs = [
        AIJob(organization_id=org_id, policy_id=policy.id, job_key=status,
              goal='Summarize evidence', status=status)
        for status in expected
    ]
    foreign_job = AIJob(
        organization_id=other_org_id, policy_id=other_policy.id, job_key='foreign-only',
        goal='Summarize other evidence', status='queued',
    )
    db_session.add_all([*jobs, foreign_job])
    # The foreign key has no matching job in the run's organization. It comes
    # before the active jobs so a missing lookup must not stop cancellation.
    run = _run(db_session, owner, status='running', keys=['foreign-only', *expected])
    command, version = _command(db_session, owner, state='running', run=run, newer_draft=True)

    assert cancel(db_session, command) == {
        'command_id': str(command.id), 'version': 1, 'state': 'cancelled',
    }

    for row in (command, version, run, foreign_job, *jobs):
        db_session.refresh(row)
    assert command.state == version.execution_state == run.status == 'cancelled'
    assert command.last_activity_at is not None
    assert version.finished_at is not None
    assert version.result == {'summary': 'Saved checkpoint'}
    assert command.current_version == 2
    draft = db_session.execute(select(WorkspaceCommandVersion).where(
        WorkspaceCommandVersion.command_id == command.id,
        WorkspaceCommandVersion.version == 2,
    )).scalar_one()
    assert (draft.execution_state, draft.text, draft.finished_at) == ('draft', 'A newer draft', None)
    assert {job.job_key: job.status for job in jobs} == expected
    assert foreign_job.status == 'queued'

    actions = db_session.scalars(select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id.in_([org_id, other_org_id]),
        AIWorkingMemory.kind == 'next_action',
    )).all()
    assert sorted((row.organization_id, row.job_key, row.content['action']) for row in actions) == [
        (org_id, 'queued', 'cancel'),
        (org_id, 'running', 'cancel'),
    ]


@pytest.mark.parametrize('status', ['completed', 'completed_with_gaps', 'failed'])
def test_cancel_preserves_a_terminal_synthesis_run(db_session, owner, status):
    run = _run(db_session, owner, status=status, keys=[])
    original_reason = run.failure_reason
    command, version = _command(db_session, owner, state='running', run=run)

    result = cancel(db_session, command)

    assert result['state'] == 'cancelled'
    db_session.refresh(run)
    db_session.refresh(version)
    assert run.status == status
    assert run.failure_reason == original_reason
    assert version.execution_state == 'cancelled'
    assert version.synthesis_run_id == run.id


def test_cancel_current_queued_version_without_synthesis_and_reject_repeat(db_session, owner):
    command, version = _command(db_session, owner, state='queued')

    assert cancel(db_session, command) == {
        'command_id': str(command.id), 'version': 1, 'state': 'cancelled',
    }
    db_session.refresh(command)
    db_session.refresh(version)
    assert command.state == version.execution_state == 'cancelled'
    assert version.synthesis_run_id is None
    assert version.result == {'summary': 'Saved checkpoint'}
    finished_at = version.finished_at
    assert finished_at is not None

    with pytest.raises(HTTPException) as error:
        cancel(db_session, command)

    assert error.value.status_code == 409
    assert error.value.detail == 'This version is already cancelled.'
    db_session.refresh(version)
    assert version.finished_at == finished_at
