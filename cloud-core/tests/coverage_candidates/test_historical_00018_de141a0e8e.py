from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeRefreshSchedule,
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.services import knowledge_web_search_service as web
from app.services.knowledge_refresh_schedule_service import process_due_schedules


NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
DUE = NOW - timedelta(minutes=1)
NEXT = datetime(2026, 12, 17, 3, tzinfo=timezone.utc)


@pytest.fixture
def make_schedule(client, register_org, db_session):
    account = register_org()

    def create(**overrides):
        name = f'Schedule target {uuid4()}'
        response = client.post(
            '/api/v1/knowledge', headers=account['headers'],
            json={'canonical_name': name, 'object_type': 'topic'},
        )
        assert response.status_code == 201, response.text
        attributes = {
            'organization_id': UUID(account['organization']['id']),
            'owner_user_id': UUID(account['user']['id']),
            'knowledge_object_id': UUID(response.json()['id']),
            'frequency': 'daily',
            'timezone_name': 'UTC',
            'local_time': '03:00',
            'status': 'active',
            'run_mode': 'recheck_urls',
            'requested_depth': 20,
            'country': 'US',
            'search_lang': 'en',
            'next_run_at': DUE,
        }
        attributes.update(overrides)
        row = KnowledgeRefreshSchedule(**attributes)
        db_session.add(row)
        db_session.commit()
        return row

    return create


def configure_discovery(db, row):
    db.add(KnowledgeWebSearchCredential(
        organization_id=row.organization_id,
        credential_ciphertext='fixture-placeholder-never-decrypted',
    ))
    db.commit()


def stored_runs(db, row):
    return db.scalars(select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.knowledge_object_id == row.knowledge_object_id,
    )).all()


def assert_no_runs(db, row):
    assert row.last_run_ids == []
    assert row.last_run_at is None
    assert stored_runs(db, row) == []


@pytest.mark.parametrize('mode', ['recheck_urls', 'discover', 'both'])
def test_due_modes_store_scoped_runs_and_advance_occurrence(db_session, make_schedule, mode):
    row = make_schedule(run_mode=mode, last_error='Earlier failure')
    if mode != 'recheck_urls':
        configure_discovery(db_session, row)
    knowledge = db_session.get(KnowledgeObject, row.knowledge_object_id)
    occurrence = row.next_run_at.isoformat()

    result = process_due_schedules(db_session, now=NOW)

    refresh_ids = result['refresh_run_ids']
    search_ids = result['search_run_ids']
    assert len(refresh_ids) == int(mode in ('recheck_urls', 'both'))
    assert len(search_ids) == int(mode in ('discover', 'both'))
    assert result['scheduled_count'] == len(refresh_ids) + len(search_ids)
    assert result['deferred_count'] == result['error_count'] == 0
    db_session.refresh(row)
    assert row.last_run_ids == refresh_ids + search_ids
    assert row.last_run_at == NOW
    assert row.last_error is None
    assert row.next_run_at == NEXT
    runs = {str(run.id): run for run in stored_runs(db_session, row)}
    assert set(runs) == set(row.last_run_ids)
    for run_id, run in runs.items():
        assert run.organization_id == row.organization_id
        assert run.owner_user_id == row.owner_user_id
        assert run.refresh_options['schedule_id'] == str(row.id)
        assert run.refresh_options['schedule_occurrence'] == occurrence
        assert run.refresh_options['auto_process_authorized'] is False
        assert run.refresh_options['authorization_expires_at'] is None
        if run_id in refresh_ids:
            assert run.mode == 'manual_update'
            assert run.refresh_options['strict_exhaustive'] is True
        else:
            assert run.mode == 'saved_keywords'
            assert run.status == 'queued'
            assert run.queries == [knowledge.canonical_name]
            assert (run.requested_depth, run.country, run.search_lang) == (20, 'US', 'en')
    assert process_due_schedules(db_session, now=NOW) == {
        'search_run_ids': [], 'refresh_run_ids': [], 'scheduled_count': 0,
        'deferred_count': 0, 'error_count': 0,
    }


@pytest.mark.parametrize('source_count', [0, 2, 8])
def test_authorized_recheck_selects_highest_ranked_sources_within_budget(
    db_session, make_schedule, monkeypatch, source_count,
):
    expires = NOW + timedelta(days=1)
    row = make_schedule(
        auto_process_authorized=True, authorization_expires_at=expires,
        max_sources_per_run=3, max_provider_requests_per_run=5,
    )
    expiry_arg = row.authorization_expires_at.isoformat()
    sources = [
        SimpleNamespace(id=None, url=f'https://fixture.example/article/{rank}', title=f'Source {rank}')
        for rank in range(1, source_count + 1)
    ]
    monkeypatch.setattr(web.refresh, 'prior_urls', lambda *args: sources)

    result = process_due_schedules(db_session, now=NOW)

    assert result['scheduled_count'] == 1
    assert result['error_count'] == 0
    run = db_session.get(KnowledgeWebSearchRun, UUID(result['refresh_run_ids'][0]))
    assert run.result_count == source_count
    assert run.refresh_options['auto_process_authorized'] is True
    assert run.refresh_options['authorization_expires_at'] == expiry_arg
    assert run.refresh_options['max_sources_per_run'] == 3
    assert run.refresh_options['max_provider_requests_per_run'] == 5
    positions = db_session.scalars(select(KnowledgeWebSearchResult.position).where(
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
    ).order_by(KnowledgeWebSearchResult.position)).all()
    assert positions == list(range(1, min(3, source_count) + 1))


@pytest.mark.parametrize('expiry', [None, NOW - timedelta(seconds=1), NOW])
def test_missing_or_expired_authorization_pauses_schedule(db_session, make_schedule, expiry):
    row = make_schedule(auto_process_authorized=True, authorization_expires_at=expiry)

    result = process_due_schedules(db_session, now=NOW)

    assert result['scheduled_count'] == 0
    assert result['deferred_count'] == 0
    assert result['error_count'] == 1
    db_session.refresh(row)
    assert row.status == 'paused'
    assert row.next_run_at is None
    assert 'authorization expired' in row.last_error.lower()
    assert_no_runs(db_session, row)


def test_due_schedule_pauses_after_knowledge_owner_is_removed(db_session, make_schedule):
    row = make_schedule()
    knowledge = db_session.get(KnowledgeObject, row.knowledge_object_id)
    knowledge.owner_user_id = None
    db_session.commit()

    result = process_due_schedules(db_session, now=NOW)

    assert result['scheduled_count'] == 0
    assert result['error_count'] == 1
    db_session.refresh(row)
    assert row.status == 'paused'
    assert row.next_run_at is None
    assert row.last_error == 'Knowledge ownership changed; schedule paused.'
    assert_no_runs(db_session, row)


def test_due_schedule_defers_while_linked_discovery_is_queued(db_session, make_schedule):
    row = make_schedule(run_mode='discover')
    configure_discovery(db_session, row)
    first = process_due_schedules(db_session, now=NOW)
    assert first['scheduled_count'] == 1
    assert first['error_count'] == 0
    queued_id, = first['search_run_ids']

    result = process_due_schedules(db_session, now=NEXT)

    assert result == {
        'search_run_ids': [], 'refresh_run_ids': [], 'scheduled_count': 0,
        'deferred_count': 1, 'error_count': 0,
    }
    db_session.refresh(row)
    assert row.next_run_at == NEXT + timedelta(minutes=15)
    assert row.last_run_at == NOW
    assert row.last_run_ids == [queued_id]
    assert 'deferred' in row.last_error
    assert [(str(run.id), run.status) for run in stored_runs(db_session, row)] == [(queued_id, 'queued')]


@pytest.mark.parametrize('frequency, status, next_run', [
    ('daily', 'active', NEXT),
    ('weekly', 'paused', None),
])
def test_missing_search_configuration_records_error_and_handles_invalid_recurrence(
    db_session, make_schedule, frequency, status, next_run,
):
    row = make_schedule(run_mode='both', frequency=frequency, weekday=None)

    result = process_due_schedules(db_session, now=NOW)

    assert result['scheduled_count'] == 0
    assert result['error_count'] == 1
    db_session.refresh(row)
    assert row.status == status
    assert row.next_run_at == next_run
    assert row.last_error == 'Online source search is not configured.'
    assert_no_runs(db_session, row)


def test_failed_discovery_rolls_back_both_runs_and_allows_other_due_work(
    db_session, make_schedule, monkeypatch,
):
    failed = make_schedule(run_mode='both', next_run_at=DUE - timedelta(minutes=1))
    healthy = make_schedule()
    configure_discovery(db_session, failed)
    original_create = web.create_run
    detail = 'Discovery setup failed: ' + 'x' * 1100

    def create_then_fail(db, **kwargs):
        original_create(db, **kwargs)
        raise HTTPException(status_code=503, detail=detail)

    monkeypatch.setattr(web, 'create_run', create_then_fail)

    result = process_due_schedules(db_session, now=NOW)

    assert result['search_run_ids'] == []
    assert result['scheduled_count'] == 1
    assert result['error_count'] == 1
    db_session.refresh(failed)
    db_session.refresh(healthy)
    assert failed.status == 'active'
    assert failed.next_run_at == NEXT
    assert failed.last_error == detail[:1000]
    assert_no_runs(db_session, failed)
    assert healthy.last_run_ids == result['refresh_run_ids']
    assert [str(run.id) for run in stored_runs(db_session, healthy)] == healthy.last_run_ids


def test_due_batch_honors_order_and_excludes_ineligible_rows(db_session, make_schedule):
    later = make_schedule()
    earliest = make_schedule(next_run_at=DUE - timedelta(minutes=1))
    excluded = [
        make_schedule(frequency='manual'),
        make_schedule(status='paused'),
        make_schedule(status='cancelled'),
        make_schedule(next_run_at=NOW + timedelta(seconds=1)),
    ]

    first = process_due_schedules(db_session, now=NOW, limit=0)
    assert first['scheduled_count'] == 1
    db_session.refresh(earliest)
    db_session.refresh(later)
    assert earliest.last_run_ids == first['refresh_run_ids']
    assert_no_runs(db_session, later)

    second = process_due_schedules(db_session, now=NOW, limit=50)
    assert second['scheduled_count'] == 1
    db_session.refresh(later)
    assert later.last_run_ids == second['refresh_run_ids']
    for row in excluded:
        db_session.refresh(row)
        assert_no_runs(db_session, row)
