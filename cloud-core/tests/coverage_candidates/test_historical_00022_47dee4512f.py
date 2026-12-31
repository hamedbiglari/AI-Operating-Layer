"""Database contracts for worker tasks invoked without a Celery broker."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from celery.exceptions import Retry
from sqlalchemy import select
from sqlalchemy.exc import NoResultFound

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


def test_vacation_handoff_survives_broker_failure(db_session, owner, support_turn, monkeypatch):
    ticket, _, pending, payload = support_turn
    dispatch = Mock(side_effect=RuntimeError('broker unavailable'))
    monkeypatch.setattr(tasks.dispatch_email_outbox, 'delay', dispatch)

    assert tasks.run_support_vacation_dialogue.run(**payload) == {'status': 'handoff'}

    db_session.refresh(ticket)
    db_session.refresh(pending)
    assert ticket.status == 'waiting_on_admin'
    assert pending.body == support_dialogue.handoff_message('en')
    outbox = db_session.scalar(select(EmailOutbox).where(
        EmailOutbox.idempotency_key == f'support:{ticket.id}:{pending.id}',
    ))
    assert outbox.status == 'pending'
    assert outbox.recipient == owner.email
    assert pending.body in outbox.text_body
    dispatch.assert_called_once_with()


def test_vacation_live_lease_leaves_reply_pending(db_session, support_turn, monkeypatch):
    ticket, message, pending, payload = support_turn
    job = AIJob(
        organization_id=ticket.organization_id, policy_id=UUID(payload['policy_id']),
        job_key=f'support:{message.id}', goal='Vacation support dialogue', stage='support',
        status='running', max_output_tokens=400, lease_owner='other-worker',
        lease_expires_at=_now() + timedelta(minutes=5),
    )
    db_session.add(job)
    db_session.commit()
    dispatch = Mock()
    monkeypatch.setattr(tasks.dispatch_email_outbox, 'delay', dispatch)
    task = tasks.run_support_vacation_dialogue
    task.push_request(id='current-worker')
    try:
        assert task.run(**payload) == {'status': 'in_progress'}
    finally:
        task.pop_request()
    db_session.refresh(job)
    db_session.refresh(pending)
    assert job.lease_owner == 'other-worker'
    assert job.status == 'running'
    assert pending.body == support_dialogue.pending_message('en')
    dispatch.assert_not_called()


def test_vacation_retries_then_checks_for_finished_turn(db_session, support_turn, monkeypatch, caplog):
    _, _, pending, payload = support_turn
    # The processor requires the singleton configuration. The finalizer can
    # recognize a finished turn before consulting that configuration.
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


def test_wallet_renewal_creates_reference_and_delivers_only_once(db_session, owner, monkeypatch):
    db_session.add(_renewal_plan(owner, _now() + timedelta(days=1)))
    db_session.commit()
    send = Mock()
    monkeypatch.setattr(email_delivery, 'send', send)

    assert tasks.process_wallet_renewals_and_notifications.run(limit=0) == {
        'renewal_scopes_checked': 1, 'renewal_requests_ready': 1, 'renewal_errors': 0,
        'email_attempted': 1, 'email_sent': 1, 'email_failed': 0,
    }
    request = db_session.scalars(select(WalletFinanceRequest).where(
        WalletFinanceRequest.organization_id == owner.organization_id,
    )).one()
    notice = db_session.scalars(select(WalletNotification).where(
        WalletNotification.finance_request_id == request.id,
    )).one()
    assert request.request_type == 'renewal' and request.amount_cents == 2500
    assert notice.email_sent_at is not None and notice.email_attempts == 1
    assert notice.email_error is None
    send.assert_called_once_with(
        to=owner.email, subject=f'AIOL wallet — {notice.title}',
        body=f'{notice.title}\n\n{notice.body}\n\nReference: {request.public_reference}'
             '\n\nSign in to your AIOL account to review this wallet notice.',
    )

    repeated = tasks.process_wallet_renewals_and_notifications.run()
    assert repeated['renewal_errors'] == repeated['email_attempted'] == 0
    assert db_session.scalars(select(WalletFinanceRequest.id).where(
        WalletFinanceRequest.organization_id == owner.organization_id,
    )).all() == [request.id]
    send.assert_called_once()


def test_wallet_filters_plans_and_records_real_renewal_conflict(db_session, owner, register_org, monkeypatch):
    other = db_session.get(User, UUID(register_org()['user']['id']))
    now = _now()
    due = _renewal_plan(owner, now + timedelta(days=1))
    far = _renewal_plan(other, now + timedelta(days=45))
    db_session.add_all([due, far])
    db_session.commit()
    wallet_finance_service.check_renewal_notice(
        db_session, organization_id=owner.organization_id, user_id=owner.id,
    )
    due.amount_cents = 4000
    db_session.commit()
    send = Mock()
    monkeypatch.setattr(email_delivery, 'send', send)

    assert tasks.process_wallet_renewals_and_notifications.run() == {
        'renewal_scopes_checked': 1, 'renewal_requests_ready': 0, 'renewal_errors': 1,
        'email_attempted': 1, 'email_sent': 1, 'email_failed': 0,
    }
    request = db_session.scalars(select(WalletFinanceRequest)).one()
    assert request.organization_id == owner.organization_id and request.amount_cents == 2500
    send.assert_called_once()


def test_wallet_email_failures_and_six_hour_retry_window(db_session, owner, register_org, monkeypatch):
    inactive = db_session.get(User, UUID(register_org()['user']['id']))
    inactive.status = UserStatus.DEACTIVATED
    now = _now()
    rows = {}
    for title, recipient, age in [
        ('sent', owner, None), ('unconfigured', owner, None), ('failed', owner, None),
        ('unexpected', owner, None), ('inactive', inactive, None), ('recent', owner, 5),
        ('retry', owner, 7),
    ]:
        row = WalletNotification(
            organization_id=recipient.organization_id, user_id=recipient.id,
            notification_type='renewal_due', title=title, body='Wallet action ready.',
            idempotency_key=f'worker:{uuid4()}', email_attempts=1 if age else 0,
            email_last_attempt_at=now - timedelta(hours=age) if age else None,
        )
        rows[title] = row
        db_session.add(row)
    db_session.commit()
    failures = {
        'unconfigured': email_delivery.DeliveryNotConfigured('SMTP unavailable'),
        'failed': email_delivery.DeliveryFailed(''),
        'unexpected': RuntimeError('transport failure'),
    }

    def deliver(*, to, subject, body):
        assert to == owner.email
        assert 'Reference:' not in body
        title = subject.removeprefix('AIOL wallet — ')
        if title in failures:
            raise failures[title]

    send = Mock(side_effect=deliver)
    monkeypatch.setattr(email_delivery, 'send', send)
    assert tasks.process_wallet_renewals_and_notifications.run() == {
        'renewal_scopes_checked': 0, 'renewal_requests_ready': 0, 'renewal_errors': 0,
        'email_attempted': 6, 'email_sent': 2, 'email_failed': 4,
    }
    db_session.expire_all()
    assert send.call_count == 5
    assert rows['sent'].email_sent_at is not None
    assert rows['retry'].email_sent_at is not None and rows['retry'].email_attempts == 2
    assert rows['recent'].email_attempts == 1 and rows['recent'].email_sent_at is None
    for title, error in {
        'inactive': 'Account is not active.', 'unconfigured': 'SMTP unavailable',
        'failed': 'Email delivery failed.', 'unexpected': 'RuntimeError',
    }.items():
        assert rows[title].email_attempts == 1
        assert rows[title].email_sent_at is None
        assert rows[title].email_last_attempt_at >= now
        assert rows[title].email_error == error
    assert tasks.process_wallet_renewals_and_notifications.run()['email_attempted'] == 0
    assert send.call_count == 5


def test_lifecycle_worker_schedules_and_drains_with_same_limit(db_session, owner, monkeypatch):
    email_campaign_service.ensure_default_campaigns(db_session)
    profile = db_session.scalar(select(EmailCampaign).where(
        EmailCampaign.campaign_key == 'profile_completion',
    ))
    profile.enabled = True
    profile.delay_minutes = 60
    owner.last_login_at = _now() - timedelta(days=2)
    owner.profile_completed_at = None
    # Registration can enqueue welcome mail. Keep it outside this test's due window.
    for message in db_session.scalars(select(EmailOutbox).where(EmailOutbox.user_id == owner.id)):
        message.scheduled_at = _now() + timedelta(days=1)
    db_session.commit()
    send = Mock()
    monkeypatch.setattr(email_delivery, 'is_configured', lambda: True)
    monkeypatch.setattr(email_delivery, 'send', send)

    assert tasks.process_lifecycle_email_campaigns.run(limit=1) == {
        'scheduled_welcome': 0, 'scheduled_profile_completion': 1, 'scheduled_inactive_90d': 0,
        'attempted': 1, 'sent': 1, 'failed': 0, 'suppressed': 0,
    }
    row = db_session.scalars(select(EmailOutbox).where(
        EmailOutbox.user_id == owner.id, EmailOutbox.campaign_key == 'profile_completion',
    )).one()
    assert row.status == 'sent' and row.sent_at is not None and row.attempts == 1
    assert send.call_args.kwargs['to'] == owner.email
    assert send.call_args.kwargs['subject'] == row.subject
    assert send.call_args.kwargs['body'] == row.text_body
    assert tasks.process_lifecycle_email_campaigns.run(limit=1) == {
        'scheduled_welcome': 0, 'scheduled_profile_completion': 0, 'scheduled_inactive_90d': 0,
        'attempted': 0, 'sent': 0, 'failed': 0, 'suppressed': 0,
    }
    send.assert_called_once()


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


def test_search_worker_missing_and_unscheduled_without_credential(db_session, search_scope, monkeypatch):
    provider = Mock()
    monkeypatch.setattr(search, 'BraveSearchProvider', provider)
    assert tasks.execute_knowledge_web_search.run(str(uuid4())) == {
        'status': 'skipped', 'reason': 'search session not found',
    }
    run = _search_run(db_session, search_scope, {})
    assert tasks.execute_knowledge_web_search.run(str(run.id)) == {
        'status': 'failed', 'reason': 'credential_unavailable',
    }
    db_session.refresh(run)
    assert run.status == 'failed' and run.completed_at is not None
    assert run.error_kind == 'credential_unavailable'
    provider.assert_not_called()


@pytest.mark.parametrize('state', ['missing', 'paused', 'expired', 'no_expiry'])
def test_search_worker_blocks_removed_paused_or_expired_schedule(
    db_session, search_scope, monkeypatch, state,
):
    schedule = None
    schedule_id = uuid4()
    if state != 'missing':
        schedule = KnowledgeRefreshSchedule(
            **search_scope, status='paused' if state == 'paused' else 'active',
            auto_process_authorized=True, next_run_at=_now() + timedelta(hours=1),
            authorization_expires_at=None if state == 'no_expiry' else _now() - timedelta(hours=1),
        )
        db_session.add(schedule)
        db_session.flush()
        schedule_id = schedule.id
    run = _search_run(db_session, search_scope, {'schedule_id': str(schedule_id)})
    provider = Mock()
    enqueue = Mock()
    monkeypatch.setattr(search, 'BraveSearchProvider', provider)
    monkeypatch.setattr(tasks.enqueue_scheduled_source_batch, 'delay', enqueue)
    reason = 'schedule_paused' if state in {'missing', 'paused'} else 'schedule_authorization_expired'

    assert tasks.execute_knowledge_web_search.run(str(run.id)) == {'status': 'failed', 'reason': reason}
    db_session.refresh(run)
    assert run.status == 'failed' and run.error_kind == reason
    assert run.started_at is None
    if state in {'expired', 'no_expiry'}:
        db_session.refresh(schedule)
        assert schedule.status == 'paused' and schedule.next_run_at is None
        assert schedule.last_error == run.error_message
        assert 'authorization expired' in schedule.last_error
    provider.assert_not_called()
    enqueue.assert_not_called()


@pytest.mark.parametrize('scenario', ['authorized', 'search_only', 'empty', 'paused_during_search'])
def test_search_worker_selects_only_when_authorized_at_completion(
    db_session, search_scope, monkeypatch, scenario,
):
    schedule = KnowledgeRefreshSchedule(
        **search_scope, status='active', auto_process_authorized=scenario != 'search_only',
        authorization_expires_at=_now() + timedelta(hours=1), max_sources_per_run=1,
    )
    db_session.add_all([schedule, KnowledgeWebSearchCredential(
        organization_id=search_scope['organization_id'], provider='brave',
        credential_ciphertext='fixture-ciphertext', credential_last4='ture',
    )])
    db_session.flush()
    run = _search_run(db_session, search_scope, {
        'schedule_id': str(schedule.id), 'auto_process_authorized': scenario != 'search_only',
    })
    monkeypatch.setattr(search.credential_crypto, 'decrypt', lambda _value: 'fake-provider-key')
    pages = Mock()

    class Provider:
        version, name, max_offset = 'fixture-v1', 'brave', 9

        def __init__(self, credential):
            assert credential == 'fake-provider-key'

        def search(self, **kwargs):
            pages(**kwargs)
            if scenario == 'paused_during_search':
                schedule.status = 'paused'
                db_session.commit()
            items = [] if scenario == 'empty' else [
                {'url': f'https://docs.example.com/{rank}', 'title': f'Result {rank}',
                 'snippet': f'Discovery {rank}', 'position': rank}
                for rank in (1, 2)
            ]
            return SimpleNamespace(items=items, more_results_available=False)

    enqueue = Mock()
    monkeypatch.setattr(search, 'BraveSearchProvider', Provider)
    monkeypatch.setattr(tasks.enqueue_scheduled_source_batch, 'delay', enqueue)
    expected_count = 0 if scenario == 'empty' else 2
    assert tasks.execute_knowledge_web_search.run(str(run.id)) == {
        'status': 'completed', 'result_count': expected_count, 'errors': 0,
    }
    db_session.expire_all()
    rows = db_session.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.run_id == run.id,
    ).order_by(KnowledgeWebSearchResult.position)).all()
    assert len(rows) == expected_count
    pages.assert_called_once_with(query='source query', country='US', search_lang='en', count=3, offset=0)
    if scenario == 'authorized':
        assert [row.selected for row in rows] == [True, False]
        enqueue.assert_called_once_with(str(run.id))
    else:
        assert all(not row.selected for row in rows)
        enqueue.assert_not_called()


def test_attachment_purge_retries_storage_failure_and_preserves_ineligible_rows(
    db_session, support_turn, monkeypatch,
):
    ticket, message, _, _ = support_turn
    now = _now()

    def attachment(name, expires_at, *, message_id=None):
        row = SupportTicketAttachment(
            organization_id=ticket.organization_id, ticket_id=ticket.id, message_id=message_id,
            filename=f'{name}.txt', content_type='text/plain', byte_size=4, sha256='a' * 64,
            expires_at=expires_at,
        )
        db_session.add(row)
        return row

    oldest = attachment('oldest', now - timedelta(days=2))
    second = attachment('second', now - timedelta(days=1))
    future = attachment('future', now + timedelta(days=1))
    claimed = attachment('claimed', None, message_id=message.id)
    db_session.commit()
    oldest_id, second_id, future_id, claimed_id = (row.id for row in (oldest, second, future, claimed))
    store = Mock()
    store.delete.side_effect = OSError('storage unavailable')
    monkeypatch.setattr(support_attachment_storage, 'get_support_attachment_store', lambda: store)

    assert tasks.purge_expired_support_ticket_attachments.run(limit=0) == 0
    store.delete.assert_called_once_with(
        organization_id=ticket.organization_id, owner_user_id=ticket.user_id, attachment_id=oldest_id,
    )
    assert db_session.get(SupportTicketAttachment, oldest_id) is not None
    assert db_session.get(SupportTicketAttachment, second_id) is not None

    store.delete.reset_mock(side_effect=True)
    assert tasks.purge_expired_support_ticket_attachments.run(limit=0) == 1
    store.delete.assert_called_once_with(
        organization_id=ticket.organization_id, owner_user_id=ticket.user_id, attachment_id=oldest_id,
    )
    db_session.expire_all()
    assert db_session.get(SupportTicketAttachment, oldest_id) is None
    assert db_session.get(SupportTicketAttachment, second_id) is not None
    assert tasks.purge_expired_support_ticket_attachments.run(limit=2) == 1
    db_session.expire_all()
    assert db_session.get(SupportTicketAttachment, second_id) is None
    assert db_session.get(SupportTicketAttachment, future_id).expires_at > now
    assert db_session.get(SupportTicketAttachment, claimed_id).message_id == message.id
    assert tasks.purge_expired_support_ticket_attachments.run() == 0
    assert [call.kwargs['attachment_id'] for call in store.delete.call_args_list] == [oldest_id, second_id]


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


def test_ai_worker_completes_empty_job_and_ignores_duplicate_and_missing_ids(db_session, create_job):
    job = create_job()
    assert tasks.run_ai_job.run(str(uuid4())) == {'skipped': True}
    result = tasks.run_ai_job.run(str(job.id))
    assert result['status'] == 'completed' and result['stop_reason'] == 'COMPLETED'
    db_session.refresh(job)
    assert job.status == 'completed' and job.lease_owner is None and job.lease_expires_at is None
    assert tasks.run_ai_job.run(str(job.id)) == {'skipped': True}


def test_ai_worker_preserves_original_error_when_review_finalization_fails(
    db_session, create_job, caplog,
):
    # A legacy malformed checkpoint fails before routing. Two review items
    # also violate the finalizer's expectation of a single review item.
    job = create_job(stage='component_audit_review', items=[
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
    records = [record for record in caplog.records if
               'Failed to persist semantic-review failure for job' in record.getMessage()]
    assert len(records) == 1 and str(job.id) in records[0].getMessage()
    assert records[0].exc_info[0].__name__ == 'MultipleResultsFound'
