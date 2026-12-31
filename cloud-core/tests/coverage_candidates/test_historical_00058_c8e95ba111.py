import asyncio
import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.api.v1 import ai_center
from app.models.ai_center import AIJob


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    # This module calls route functions directly and does not use Redis.
    pass


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class JobSession:
    def __init__(self, job, clock, query_seconds=0):
        self.job = job
        self.clock = clock
        self.query_seconds = query_seconds
        self.closed = False

    def execute(self, statement):
        assert not self.closed
        self.clock.now += self.query_seconds
        return SimpleNamespace(scalar_one_or_none=lambda: self.job)

    def close(self):
        self.closed = True


@pytest.fixture
def stream_case(monkeypatch):
    clock = FakeClock()
    user = SimpleNamespace(id=uuid4(), organization_id=uuid4())
    job_id, policy_id = uuid4(), uuid4()
    job_key = 'progress-example'

    def make_job(status='running', *, stage='chat', owner_id=user.id, resume_after=None):
        return AIJob(
            id=job_id,
            organization_id=user.organization_id,
            job_key=job_key,
            policy_id=policy_id,
            goal='Track processing progress',
            stage=stage,
            status=status,
            created_by_user_id=owner_id,
            retry_count=0,
            switch_count=0,
            auto_resume_count=0,
            resume_after=resume_after,
        )

    def open_stream(*polls):
        sessions = [JobSession(job, clock, seconds) for job, seconds in polls]
        remaining = iter(sessions)

        def session_factory():
            session = next(remaining, None)
            assert session is not None, 'Unexpected extra stream poll'
            return session

        monkeypatch.setattr(ai_center, 'stream_session_factory', session_factory)
        monkeypatch.setattr(ai_center.ai_job_service, '_counts', lambda db, job: {'total': 0})
        request_db = JobSession(make_job(), clock)
        # Restore the real time module before asyncio starts. The route's
        # generator keeps the fake clock captured by its local import.
        with monkeypatch.context() as scoped:
            scoped.setitem(sys.modules, 'time', clock)
            response = ai_center.job_events(job_key, user=user, db=request_db)
        assert response.media_type == 'text/event-stream'
        assert response.headers['cache-control'] == 'no-store'
        assert response.headers['x-accel-buffering'] == 'no'
        return response, sessions

    return SimpleNamespace(clock=clock, make_job=make_job, open_stream=open_stream)


def read_events(response):
    async def collect():
        return [frame async for frame in response.body_iterator]

    events = []
    for frame in asyncio.run(collect()):
        assert frame.endswith('\n\n')
        if frame == ': keep-alive\n\n':
            events.append(('keep-alive', None))
            continue
        event_line, data_line = frame.strip().splitlines()
        assert event_line.startswith('event: ')
        assert data_line.startswith('data: ')
        events.append((event_line.removeprefix('event: '), json.loads(data_line.removeprefix('data: '))))
    return events


@pytest.mark.parametrize(
    ('change', 'detail'),
    [
        ('deleted', 'job no longer exists'),
        ('different_owner', 'AI job not found'),
        ('missing_owner', 'AI job not found'),
    ],
)
def test_stream_stops_when_job_disappears_or_becomes_private(stream_case, change, detail):
    changed_job = None
    if change != 'deleted':
        owner_id = uuid4() if change == 'different_owner' else None
        changed_job = stream_case.make_job(owner_id=owner_id)
    response, sessions = stream_case.open_stream((changed_job, 0))

    assert read_events(response) == [('error', {'detail': detail})]
    assert sessions[0].closed
    assert stream_case.clock.sleeps == []


def test_stream_deduplicates_progress_and_resets_heartbeat_timer(stream_case):
    other_member = uuid4()
    running = stream_case.make_job(stage='research', owner_id=other_member)
    completed = stream_case.make_job('completed', stage='research', owner_id=other_member)
    response, sessions = stream_case.open_stream(
        (running, 0),
        (running, 14),  # Exactly 15 seconds since the heartbeat timer started.
        (running, 1),
        (running, 0),
        (completed, 0),
    )

    events = read_events(response)

    assert [kind for kind, _ in events] == ['progress', 'keep-alive', 'progress', 'end']
    assert events[0][1]['job_key'] == running.job_key
    assert events[0][1]['status'] == 'running'
    assert events[2][1]['id'] == str(completed.id)
    assert events[2][1]['status'] == 'completed'
    assert events[3][1] == {'status': 'completed'}
    assert stream_case.clock.sleeps == [1.0] * 4
    assert all(session.closed for session in sessions)


@pytest.mark.parametrize(('query_seconds', 'expected_end'), [(599.0, 600.0), (599.5, 600.5)])
def test_stream_times_out_without_polling_again_after_deadline(stream_case, query_seconds, expected_end):
    response, sessions = stream_case.open_stream((stream_case.make_job(), query_seconds))

    events = read_events(response)

    assert [kind for kind, _ in events] == ['progress', 'keep-alive', 'end']
    assert events[0][1]['status'] == 'running'
    assert events[1] == ('keep-alive', None)
    assert events[2] == ('end', {'status': 'stream_timeout'})
    assert sessions[0].closed
    # Characterize the deadline check at the next loop entry after the full sleep.
    assert stream_case.clock.sleeps == [1.0]
    assert stream_case.clock.now == expected_end


def test_stream_ends_after_reporting_a_scheduled_resume(stream_case):
    resume_after = datetime(2026, 1, 1, tzinfo=timezone.utc)
    blocked = stream_case.make_job('blocked', resume_after=resume_after)
    queued = stream_case.make_job('queued')
    completed = stream_case.make_job('completed')
    response, sessions = stream_case.open_stream((blocked, 0), (queued, 0), (completed, 0))

    events = read_events(response)

    assert [kind for kind, _ in events] == ['progress', 'end']
    assert events[0][1]['status'] == 'blocked'
    assert events[0][1]['resume_after'] == resume_after.isoformat()
    assert events[1] == ('end', {'status': 'blocked'})
    assert stream_case.clock.sleeps == []
    assert [session.closed for session in sessions] == [True, False, False]
