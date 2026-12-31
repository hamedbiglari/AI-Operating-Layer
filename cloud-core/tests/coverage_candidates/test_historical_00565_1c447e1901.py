from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.ai_execution import AIExecution
from app.models.enums import VisibilityPlatform
from app.models.organization import Organization
from app.models.visibility_project import VisibilityProject, VisibilityRun
from app.services import ai_execution_service as service


@pytest.fixture
def organization_id(db_session: Session):
    unique_name = f'execution-regression-{uuid4().hex}'
    organization = Organization(name=unique_name, slug=unique_name)
    db_session.add(organization)
    db_session.flush()
    return organization.id


@pytest.fixture
def make_run(db_session: Session, organization_id):
    project = VisibilityProject(
        organization_id=organization_id,
        name=f'execution-project-{uuid4().hex}',
    )
    db_session.add(project)
    db_session.flush()

    def create():
        run = VisibilityRun(
            organization_id=organization_id,
            project_id=project.id,
            platform=VisibilityPlatform.OTHER,
            provider_name='test-provider',
        )
        db_session.add(run)
        db_session.flush()
        return run

    return create


@pytest.fixture
def make_execution(db_session: Session, organization_id):
    base_time = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def create(run, *, minute=0, previous=None, status='succeeded'):
        started_at = base_time + timedelta(minutes=minute)
        execution = AIExecution(
            organization_id=organization_id,
            parent_type='visibility_run',
            visibility_run_id=run.id,
            operation_type='chat',
            provider='test-provider',
            model='test-model',
            status=status,
            started_at=started_at,
            completed_at=started_at + timedelta(seconds=1),
            previous_execution_id=previous.id if previous is not None else None,
            attempt_reason='retry' if previous is not None else None,
        )
        db_session.add(execution)
        db_session.flush()
        return execution

    return create


def test_execution_chain_returns_only_ancestors_in_attempt_order(
    db_session, organization_id, make_run, make_execution
):
    run = make_run()
    root = make_execution(run, minute=0, status='failed')
    retry = make_execution(run, minute=2, previous=root, status='failed')
    final = make_execution(run, minute=3, previous=retry)
    make_execution(run, minute=1, previous=root)
    make_execution(run, minute=4)
    caller_id = uuid4()

    def chain_ids(execution_id):
        return [
            row.id
            for row in service.execution_chain(
                db_session,
                execution_id=execution_id,
                organization_id=organization_id,
                user_id=caller_id,
            )
        ]

    assert chain_ids(final.id) == [root.id, retry.id, final.id]
    assert chain_ids(retry.id) == [root.id, retry.id]
    assert chain_ids(root.id) == [root.id]


@pytest.mark.parametrize('lookup', ['unknown-execution', 'other-tenant'])
def test_execution_chain_returns_empty_for_inaccessible_anchor(
    db_session, organization_id, make_run, make_execution, lookup
):
    existing = make_execution(make_run())
    execution_id = uuid4() if lookup == 'unknown-execution' else existing.id
    scope_id = organization_id if lookup == 'unknown-execution' else uuid4()

    assert service.execution_chain(
        db_session,
        execution_id=execution_id,
        organization_id=scope_id,
        user_id=uuid4(),
    ) == []


def test_execution_chain_returns_empty_if_anchor_disappears_after_lookup(
    db_session, organization_id, make_run, make_execution, monkeypatch
):
    run = make_run()
    caller_id = uuid4()
    real_get_execution = service.get_execution
    verified_ids = []
    savepoint = db_session.begin_nested()
    try:
        execution_id = make_execution(run).id

        def lookup_then_remove(session, **scope):
            execution = real_get_execution(session, **scope)
            assert execution is not None
            verified_ids.append(execution.id)
            # Undo the insert after authorization and before the recursive query.
            savepoint.rollback()
            return execution

        monkeypatch.setattr(service, 'get_execution', lookup_then_remove)

        assert service.execution_chain(
            db_session,
            execution_id=execution_id,
            organization_id=organization_id,
            user_id=caller_id,
        ) == []
        assert verified_ids == [execution_id]
        assert real_get_execution(
            db_session,
            execution_id=execution_id,
            organization_id=organization_id,
            user_id=caller_id,
        ) is None
    finally:
        if savepoint.is_active:
            savepoint.rollback()
