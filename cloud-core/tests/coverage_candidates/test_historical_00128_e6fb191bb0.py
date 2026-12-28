from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.enums import SyncJobStatus, SyncJobType
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeRefreshSchedule,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.sync_job import SyncJob
from app.services import knowledge_refresh_schedule_service as schedule_service
from app.services.knowledge_refresh_schedule_service import (
    _has_active_scheduled_run,
    change_state,
    save_schedule,
)


NOW = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
NEXT_DAILY = NOW + timedelta(days=1)
EXPIRY_ERROR = 'Automatic processing needs a future, timezone-aware authorization expiry.'
EXPIRED_ERROR = 'Automatic processing authorization has expired.'
STATE_ERROR = 'Choose active, paused or cancelled.'
TIME_ERROR = 'Use a valid IANA timezone and local time.'
CHOICE_ERROR = 'Choose a supported schedule and run mode.'


@pytest.fixture
def make_target(client, register_org, db_session):
    def create():
        account = register_org(email=f'{uuid4()}@example.dev')
        response = client.post(
            '/api/v1/knowledge',
            headers=account['headers'],
            json={'canonical_name': 'Scheduled test topic', 'object_type': 'topic'},
        )
        assert response.status_code == 201, response.text
        knowledge = db_session.get(KnowledgeObject, UUID(response.json()['id']))
        assert knowledge is not None
        return {
            'organization_id': UUID(account['organization']['id']),
            'user_id': UUID(account['user']['id']),
            'knowledge': knowledge,
        }

    return create


@pytest.fixture
def target(make_target):
    return make_target()


def schedule_values(**overrides):
    return {
        'frequency': 'daily',
        'timezone': 'UTC',
        'local_time': '03:00',
        'run_mode': 'recheck_urls',
        'depth': 37,
        'country': 'US',
        'search_lang': 'en',
        'status': 'active',
        'auto_process_authorized': False,
        'max_sources_per_run': 7,
        'max_provider_requests_per_run': 11,
        **overrides,
    }


def audits(db, schedule_id, action):
    return list(db.scalars(select(AuditLog).where(
        AuditLog.resource_type == 'knowledge_refresh_schedule',
        AuditLog.resource_id == schedule_id,
        AuditLog.action == action,
    )))


@pytest.fixture
def schedule(db_session, target):
    return save_schedule(db_session, **target, values=schedule_values(), now=NOW)


def test_save_creates_and_updates_one_owner_schedule(db_session, target):
    offset = timezone(timedelta(hours=3, minutes=30))
    expiry = (NOW + timedelta(hours=1)).astimezone(offset)
    row = save_schedule(
        db_session,
        **target,
        values=schedule_values(
            weekday=6, day_of_month=28, month_of_year=12, interval_days=7,
            auto_process_authorized=True, authorization_expires_at=expiry,
        ),
        now=NOW.astimezone(offset),
    )
    schedule_id = row.id
    db_session.expire_all()
    assert row.organization_id == target['organization_id']
    assert row.owner_user_id == target['user_id']
    assert row.knowledge_object_id == target['knowledge'].id
    assert (row.frequency, row.timezone_name, row.local_time) == ('daily', 'UTC', '03:00')
    assert (row.weekday, row.day_of_month, row.month_of_year, row.interval_days) == (6, 28, 12, 7)
    assert (row.run_mode, row.requested_depth, row.country, row.search_lang) == ('recheck_urls', 37, 'US', 'en')
    assert (row.max_sources_per_run, row.max_provider_requests_per_run) == (7, 11)
    assert row.auto_process_authorized is True
    assert row.authorization_expires_at == NOW + timedelta(hours=1)
    assert row.next_run_at == NEXT_DAILY
    original_audit, = audits(db_session, schedule_id, 'knowledge_refresh_schedule.saved')
    assert original_audit.organization_id == target['organization_id']
    assert original_audit.user_id == target['user_id']
    assert original_audit.new_value == {
        'frequency': 'daily', 'run_mode': 'recheck_urls', 'status': 'active',
        'auto_process_authorized': True,
    }

    row.last_error = 'prior failure'
    row.last_run_at = NOW - timedelta(days=1)
    row.last_run_ids = [str(uuid4())]
    run_ids = list(row.last_run_ids)
    db_session.commit()
    updated = save_schedule(
        db_session, **target,
        values=schedule_values(status='paused', run_mode='both', authorization_expires_at=expiry),
        now=NOW,
    )
    assert updated.id == schedule_id
    db_session.expire_all()
    assert updated.status == 'paused'
    assert updated.next_run_at is None
    assert updated.last_error is None
    assert updated.last_run_at == NOW - timedelta(days=1)
    assert updated.last_run_ids == run_ids
    assert updated.auto_process_authorized is False
    assert updated.authorization_expires_at is None
    assert (updated.weekday, updated.day_of_month, updated.month_of_year, updated.interval_days) == (None, None, None, None)
    saved = audits(db_session, schedule_id, 'knowledge_refresh_schedule.saved')
    assert len(saved) == 2
    assert {entry.new_value['status'] for entry in saved} == {'active', 'paused'}
    paused_audit = next(entry for entry in saved if entry.new_value['status'] == 'paused')
    assert paused_audit.new_value == {
        'frequency': 'daily', 'run_mode': 'both', 'status': 'paused',
        'auto_process_authorized': False,
    }


def test_save_active_manual_schedule_has_no_next_run(db_session, target):
    row = save_schedule(db_session, **target, values=schedule_values(frequency='manual'), now=NOW)
    assert row.status == 'active'
    assert row.frequency == 'manual'
    assert row.next_run_at is None


def test_save_existing_schedule_rejects_another_owner(db_session, target, schedule, make_target):
    other = make_target()
    with pytest.raises(HTTPException) as error:
        save_schedule(
            db_session, **{**target, 'user_id': other['user_id']},
            values=schedule_values(status='cancelled'), now=NOW,
        )
    assert (error.value.status_code, error.value.detail) == (404, 'Schedule not found')
    db_session.refresh(schedule)
    assert schedule.owner_user_id == target['user_id']
    assert schedule.status == 'active'
    assert schedule.next_run_at == NEXT_DAILY
    assert len(audits(db_session, schedule.id, 'knowledge_refresh_schedule.saved')) == 1


@pytest.mark.parametrize(('overrides', 'detail'), [
    ({'frequency': 'hourly'}, CHOICE_ERROR),
    ({'run_mode': 'unsupported'}, CHOICE_ERROR),
    ({'status': 'unsupported'}, STATE_ERROR),
    ({'timezone': 'Mars/Olympus'}, TIME_ERROR),
    ({'local_time': '03:00:00'}, TIME_ERROR),
    ({'frequency': 'weekly'}, 'Weekly schedules need a weekday from 0 through 6.'),
    ({'auto_process_authorized': True}, EXPIRY_ERROR),
    ({'auto_process_authorized': True, 'authorization_expires_at': NOW.replace(tzinfo=None)}, EXPIRY_ERROR),
    ({'auto_process_authorized': True, 'authorization_expires_at': NOW - timedelta(seconds=1)}, EXPIRY_ERROR),
    ({'auto_process_authorized': True, 'authorization_expires_at': NOW}, EXPIRY_ERROR),
])
def test_save_rejects_invalid_input_without_persisting_a_schedule(db_session, target, overrides, detail):
    knowledge_id = target['knowledge'].id
    with pytest.raises(HTTPException) as error, db_session.begin_nested():
        save_schedule(db_session, **target, values=schedule_values(**overrides), now=NOW)
    assert (error.value.status_code, error.value.detail) == (422, detail)
    assert db_session.scalar(select(KnowledgeRefreshSchedule.id).where(
        KnowledgeRefreshSchedule.organization_id == target['organization_id'],
        KnowledgeRefreshSchedule.knowledge_object_id == knowledge_id,
    )) is None


def test_save_rejects_expiry_equal_to_now_without_changing_existing_schedule(db_session, target, schedule):
    schedule_id = schedule.id
    expiry = NOW.astimezone(timezone(timedelta(hours=3, minutes=30)))
    with pytest.raises(HTTPException) as error, db_session.begin_nested():
        save_schedule(
            db_session,
            **target,
            values=schedule_values(
                run_mode='both', auto_process_authorized=True, authorization_expires_at=expiry,
            ),
            now=NOW,
        )
    assert (error.value.status_code, error.value.detail) == (422, EXPIRY_ERROR)
    db_session.refresh(schedule)
    assert schedule.status == 'active'
    assert schedule.run_mode == 'recheck_urls'
    assert schedule.auto_process_authorized is False
    assert schedule.authorization_expires_at is None
    assert schedule.next_run_at == NEXT_DAILY
    original_audit, = audits(db_session, schedule_id, 'knowledge_refresh_schedule.saved')
    assert original_audit.new_value['run_mode'] == 'recheck_urls'


def test_save_active_rechecks_authorization_expiry_before_scheduling(
    db_session, target, schedule, monkeypatch,
):
    expiry = NOW + timedelta(hours=1)
    real_as_utc = schedule_service._as_utc
    expiry_calls = 0

    def changing_as_utc(value):
        nonlocal expiry_calls
        if value == expiry:
            expiry_calls += 1
            if expiry_calls >= 3:
                return NOW - timedelta(seconds=1)
        return real_as_utc(value)

    monkeypatch.setattr(schedule_service, '_as_utc', changing_as_utc)
    schedule_id = schedule.id
    with pytest.raises(HTTPException) as error, db_session.begin_nested():
        save_schedule(
            db_session,
            **target,
            values=schedule_values(
                run_mode='both',
                auto_process_authorized=True,
                authorization_expires_at=expiry,
            ),
            now=NOW,
        )
    assert (error.value.status_code, error.value.detail) == (422, EXPIRED_ERROR)
    db_session.refresh(schedule)
    assert schedule.status == 'active'
    assert schedule.run_mode == 'recheck_urls'
    assert schedule.auto_process_authorized is False
    assert schedule.authorization_expires_at is None
    assert schedule.next_run_at == NEXT_DAILY
    original_audit, = audits(db_session, schedule_id, 'knowledge_refresh_schedule.saved')
    assert original_audit.new_value['run_mode'] == 'recheck_urls'


def test_change_state_pauses_resumes_and_cancels_with_audits(db_session, schedule):
    schedule_id = schedule.id
    resume_at = NOW + timedelta(days=2, hours=1)
    for previous, state, clock, expected_next in (
        ('active', 'paused', NOW, None),
        ('paused', 'active', resume_at, NOW + timedelta(days=3)),
        ('active', 'cancelled', resume_at, None),
    ):
        assert schedule.status == previous
        schedule.last_error = 'prior failure'
        changed = change_state(db_session, row=schedule, state=state, now=clock)
        assert changed.id == schedule_id
        db_session.refresh(changed)
        assert changed.status == state
        assert changed.next_run_at == expected_next
        assert changed.last_error is None

    entries = audits(db_session, schedule_id, 'knowledge_refresh_schedule.state_changed')
    assert len(entries) == 3
    assert {(entry.old_value['status'], entry.new_value['status']) for entry in entries} == {
        ('active', 'paused'), ('paused', 'active'), ('active', 'cancelled'),
    }
    assert all(entry.organization_id == schedule.organization_id for entry in entries)
    assert all(entry.user_id == schedule.owner_user_id for entry in entries)


def test_change_state_resumes_with_future_authorization(db_session, target):
    expiry = NEXT_DAILY + timedelta(days=1)
    row = save_schedule(
        db_session, **target,
        values=schedule_values(status='paused', auto_process_authorized=True, authorization_expires_at=expiry),
        now=NOW,
    )
    resumed = change_state(db_session, row=row, state='active', now=NOW)
    assert resumed.status == 'active'
    assert resumed.next_run_at == NEXT_DAILY
    assert resumed.auto_process_authorized is True
    assert resumed.authorization_expires_at == expiry


@pytest.mark.parametrize(('state', 'stored_changes', 'detail'), [
    ('unsupported', {}, STATE_ERROR),
    ('active', {'auto_process_authorized': True}, EXPIRED_ERROR),
    ('active', {'auto_process_authorized': True, 'authorization_expires_at': NOW}, EXPIRED_ERROR),
    ('active', {'auto_process_authorized': True, 'authorization_expires_at': NOW - timedelta(seconds=1)}, EXPIRED_ERROR),
    ('active', {'timezone_name': 'Mars/Olympus'}, TIME_ERROR),
])
def test_change_state_rejects_invalid_transition(db_session, target, state, stored_changes, detail):
    row = save_schedule(db_session, **target, values=schedule_values(status='paused'), now=NOW)
    for field, value in stored_changes.items():
        setattr(row, field, value)
    row.last_error = 'prior failure'
    db_session.commit()

    with pytest.raises(HTTPException) as error, db_session.begin_nested():
        change_state(db_session, row=row, state=state, now=NOW)
    assert (error.value.status_code, error.value.detail) == (422, detail)
    db_session.refresh(row)
    assert row.status == 'paused'
    assert row.next_run_at is None
    assert row.last_error == 'prior failure'
    assert audits(db_session, row.id, 'knowledge_refresh_schedule.state_changed') == []


@pytest.fixture
def make_run(db_session, schedule):
    def create(**overrides):
        fields = {
            'organization_id': schedule.organization_id,
            'owner_user_id': schedule.owner_user_id,
            'knowledge_object_id': schedule.knowledge_object_id,
            'mode': 'manual_update',
            'status': 'completed',
            'knowledge_update_status': 'not_started',
            'refresh_options': {'schedule_id': str(schedule.id)},
            **overrides,
        }
        run = KnowledgeWebSearchRun(**fields)
        db_session.add(run)
        db_session.flush()
        return run

    return create


@pytest.mark.parametrize(('status', 'update_status'), [
    ('queued', 'not_started'),
    ('running', 'not_started'),
    ('completed', 'queued'),
    ('completed', 'processing'),
])
def test_active_scheduled_run_tracks_search_and_update_lifecycle(
    db_session, schedule, make_run, status, update_status,
):
    assert _has_active_scheduled_run(db_session, schedule) is False
    run = make_run(status=status, knowledge_update_status=update_status)
    assert _has_active_scheduled_run(db_session, schedule) is True

    run.status = 'completed'
    run.knowledge_update_status = 'completed_no_change'
    db_session.flush()
    assert _has_active_scheduled_run(db_session, schedule) is False


@pytest.mark.parametrize('job_status', [SyncJobStatus.QUEUED, SyncJobStatus.RUNNING, SyncJobStatus.RETRYING])
def test_active_scheduled_run_tracks_linked_ingestion_job(db_session, schedule, make_run, job_status):
    run = make_run()
    job = SyncJob(
        organization_id=run.organization_id, owner_user_id=run.owner_user_id,
        job_type=SyncJobType.DOCUMENT_INGESTION, status=job_status,
    )
    db_session.add(job)
    db_session.flush()
    assert _has_active_scheduled_run(db_session, schedule) is False

    url = 'https://example.invalid/scheduled-result'
    result = KnowledgeWebSearchResult(
        organization_id=run.organization_id, run_id=run.id, ingestion_job_id=job.id,
        url=url, normalized_url=url, url_hash='a' * 64, position=1,
    )
    db_session.add(result)
    db_session.flush()
    assert _has_active_scheduled_run(db_session, schedule) is True

    run.refresh_options = {'schedule_id': str(uuid4())}
    db_session.flush()
    assert _has_active_scheduled_run(db_session, schedule) is False
    run.refresh_options = {'schedule_id': str(schedule.id)}
    job.status = SyncJobStatus.SUCCEEDED
    db_session.flush()
    assert _has_active_scheduled_run(db_session, schedule) is False


def test_active_scheduled_run_ignores_mismatched_scope(db_session, schedule, make_run, make_target):
    other = make_target()
    for overrides in (
        {'organization_id': other['organization_id']},
        {'owner_user_id': other['user_id']},
        {'knowledge_object_id': other['knowledge'].id},
        {'refresh_options': {'schedule_id': str(uuid4())}},
        {'refresh_options': {}},
    ):
        make_run(status='running', knowledge_update_status='processing', **overrides)
        assert _has_active_scheduled_run(db_session, schedule) is False

    make_run(status='running')
    assert _has_active_scheduled_run(db_session, schedule) is True
