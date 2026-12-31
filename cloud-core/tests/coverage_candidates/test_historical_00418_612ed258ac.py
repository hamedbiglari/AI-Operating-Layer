"""Database contracts for worker tasks invoked without a Celery broker."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from celery.exceptions import Retry
from sqlalchemy import select
from sqlalchemy.exc import MultipleResultsFound, NoResultFound

from app.db import session as database
from app.models.ai_center import AIJob, AIRoutingPolicy
from app.models.enums import UserStatus
from app.models.knowledge_web_search import (
    KnowledgeRefreshSchedule,
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.lifecycle_email import EmailCampaign, EmailOutbox
from app.models.support_ticket import (
    SupportTicket,
    SupportTicketAttachment,
    SupportTicketMessage,
    SupportVacation,
)
from app.models.user import User
from app.models.wallet_finance import WalletFinanceRequest, WalletNotification, WalletRenewalPlan
from app.services import ai_job_service, ai_memory_service, email_campaign_service, email_delivery
from app.services import knowledge_web_search_service as search
from app.services import support_attachment_storage, support_dialogue, wallet_finance_service
from app.workers import tasks


@pytest.fixture(autouse=True)
def worker_database(db_session, monkeypatch):
    # The fixture owns the connection, outer transaction and final close.
    with monkeypatch.context() as patch:
        patch.setattr(db_session, 'close', lambda: None)
        patch.setattr(tasks, 'SessionLocal', lambda: db_session)
        patch.setattr(database, 'SessionLocal', lambda: db_session)
        yield db_session


@pytest.fixture
def owner(db_session, register_org):
    account = register_org()
    return db_session.get(User, UUID(account['user']['id']))


def _now():
    return datetime.now(timezone.utc)


def _policy(db, owner):
    policy = AIRoutingPolicy(
        organization_id=owner.organization_id, name=f'worker-{uuid4()}', mode='manual_single',
    )
    db.add(policy)
    db.flush()
    return policy


@pytest.fixture
def support_turn(db_session, owner):
    policy = _policy(db_session, owner)
    config = db_session.get(SupportVacation, 1)
    if config is None:
        config = SupportVacation(id=1)
        db_session.add(config)
    config.enabled = True
    config.answers = []
    config.generation = 1
    config.policy_id = policy.id
    now = _now()
    ticket = SupportTicket(
        organization_id=owner.organization_id, user_id=owner.id, subject='Vacation support',
        category='technical', priority='normal', status='waiting_on_admin', language='en',
        last_message_at=now,
    )
    db_session.add(ticket)
    db_session.flush()
    message = SupportTicketMessage(
        organization_id=owner.organization_id, ticket_id=ticket.id, author_user_id=owner.id,
        author_kind='user', source='dashboard', body='Can you help me?',
        created_at=now - timedelta(seconds=1),
    )
    pending = SupportTicketMessage(
        organization_id=owner.organization_id, ticket_id=ticket.id, author_kind='assistant',
        source='dashboard', body=support_dialogue.pending_message('en'), created_at=now,
    )
    db_session.add_all([message, pending])
    db_session.commit()
    payload = {
        'ticket_id': str(ticket.id), 'user_message_id': str(message.id),
        'assistant_message_id': str(pending.id), 'generation': 1, 'policy_id': str(policy.id),
    }
    return ticket, message, pending, payload






def test_vacation_retries_then_checks_for_finished_turn(db_session, support_turn, monkeypatch, caplog):
    _, _, pending, payload = support_turn
    # The finalizer can recognize a finished turn without the singleton configuration.
    pending.body = 'A previously completed reply.'
    db_session.delete(db_session.get(SupportVacation, 1))
    db_session.commit()
    dispatch = Mock()
    monkeypatch.setattr(tasks.dispatch_email_outbox, 'delay', dispatch)
    task = tasks.run_support_vacation_dialogue
    task.push_request(id='retrying', retries=0, called_directly=False, is_eager=True)
    try:
        with pytest.raises(Retry) as retried:
            task.run(**payload)
    finally:
        task.pop_request()
    assert isinstance(retried.value.exc, NoResultFound)
    dispatch.assert_not_called()

    task.push_request(id='retrying', retries=task.max_retries)
    try:
        assert task.run(**payload) == {'status': 'already_finished'}
    finally:
        task.pop_request()
    db_session.refresh(pending)
    assert pending.body == 'A previously completed reply.'
    assert f'exhausted retries for ticket {payload["ticket_id"]}' in caplog.text
    dispatch.assert_called_once_with()


def _renewal_plan(user, due, *, enabled=True):
    return WalletRenewalPlan(
        organization_id=user.organization_id, user_id=user.id, amount_cents=2500,
        currency='USD', renewal_day=15, notice_days=5, enabled=enabled, next_due_at=due,
    )










@pytest.fixture
def search_scope(client, register_org):
    account = register_org()
    response = client.post('/api/v1/knowledge', headers=account['headers'], json={
        'canonical_name': 'Worker discovery target', 'object_type': 'topic',
    })
    assert response.status_code == 201, response.text
    return {
        'organization_id': UUID(account['organization']['id']),
        'owner_user_id': UUID(account['user']['id']),
        'knowledge_object_id': UUID(response.json()['id']),
    }


def _search_run(db, scope, options):
    run = KnowledgeWebSearchRun(
        **scope, mode='manual_update', provider='brave', status='queued', queries=['source query'],
        requested_depth=3, country='US', search_lang='en', refresh_options=options,
    )
    db.add(run)
    db.commit()
    return run










@pytest.fixture
def create_job(db_session, owner, monkeypatch):
    monkeypatch.setattr(ai_memory_service.walrus, 'mirror_write', lambda *_args, **_kwargs: False)
    policy = _policy(db_session, owner)

    def create(*, stage=None, items=()):
        job, created = ai_job_service.create_job(
            db_session, organization_id=owner.organization_id, job_key=f'worker:{uuid4()}',
            goal='Exercise durable worker state', policy_id=policy.id, user_id=owner.id,
            stage=stage, items=list(items),
        )
        assert created
        return job

    return create




@pytest.mark.parametrize('stage', [None, 'component_audit_review'], ids=['ordinary', 'semantic-review'])
def test_ai_worker_preserves_original_error_and_releases_lease(
    db_session, create_job, caplog, stage,
):
    # A legacy malformed checkpoint fails before routing. The two items also
    # violate the semantic-review finalizer's single-item expectation.
    job = create_job(stage=stage, items=[
        {'key': str(uuid4()), 'prompt': 'Review a component.'},
        {'key': str(uuid4()), 'prompt': 'Review another component.'},
    ])
    ai_memory_service.write(
        db_session, organization_id=job.organization_id, job_key=job.job_key,
        kind='processing_checkpoint', created_by='system',
        content={'excluded_accounts': ['invalid-account-id']},
    )

    with pytest.raises(ValueError, match='badly formed hexadecimal UUID string'):
        tasks.run_ai_job.run(str(job.id))

    db_session.refresh(job)
    assert job.status == 'blocked' and job.stop_reason == 'WORKER_ERROR'
    assert job.lease_owner is None and job.lease_expires_at is None
    assert job.resume_after is None
    records = [
        record for record in caplog.records
        if record.name == tasks.__name__
        and 'Failed to persist semantic-review failure for job' in record.getMessage()
    ]
    if stage == 'component_audit_review':
        assert len(records) == 1
        assert str(job.id) in records[0].getMessage()
        assert records[0].exc_info is not None
        assert records[0].exc_info[0] is MultipleResultsFound
    else:
        assert records == []
