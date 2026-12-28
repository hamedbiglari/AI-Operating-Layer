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










def test_change_state_pauses_resumes_and_cancels_with_audits(db_session, schedule):
    schedule_id = schedule.id
    resume_at = NOW + timedelta(days=2, hours=1)
    for previous, state, clock, expected_next in (
        ('active', 'paused', NOW, None),
        ('paused', 'active', resume_at, NOW + timedelta(days=3)),
        ('active', 'cancelled', resume_at, None),
    ):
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
