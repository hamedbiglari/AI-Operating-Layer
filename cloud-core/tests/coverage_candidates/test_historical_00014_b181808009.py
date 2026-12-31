from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.enums import SignalPresence, VisibilityPlatform, VisibilityTestType
from app.models.visibility import VisibilityTest
from app.models.visibility_project import (
    VisibilityEvent,
    VisibilityProject,
    VisibilityRun,
    VisibilitySnapshot,
)
from app.services.visibility_run_service import build_snapshot, detect_events


CAPTURED_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
SIGNALS = ('mentioned', 'cited', 'recommended', 'product_present', 'url_present')
COUNTS = ('mention_present', 'citation_present', 'recommendation_present',
          'product_present', 'url_present')


@pytest.fixture
def project(db_session, register_org):
    organization = register_org()
    row = VisibilityProject(
        organization_id=UUID(organization['organization']['id']),
        name='Visibility service test',
    )
    db_session.add(row)
    db_session.flush()
    return row


def make_run(db, project, platform=VisibilityPlatform.CHATGPT):
    run = VisibilityRun(
        organization_id=project.organization_id,
        project_id=project.id,
        platform=platform,
        market='US',
        language='en',
        methodology_version='test-method',
        provider_name='fixture',
        provider_version='test-version',
    )
    db.add(run)
    db.flush()
    return run


def add_observation(db, run, outcome, present):
    db.add(VisibilityTest(
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        platform=run.platform,
        test_type=VisibilityTestType.BRAND_QUERY,
        prompt=f'Observation for {outcome}',
        tested_at=CAPTURED_AT,
        provider_outcome=outcome,
        **{field: SignalPresence.PRESENT if field in present else SignalPresence.NOT_CHECKED
           for field in SIGNALS},
    ))


def make_snapshot(db, project, days, counts, platform=VisibilityPlatform.CHATGPT):
    run = make_run(db, project, platform)
    snapshot = VisibilitySnapshot(
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        platform=run.platform,
        observations_total=5,
        observations_tested=3,
        captured_at=CAPTURED_AT + timedelta(days=days),
        **dict(zip(COUNTS, counts)),
    )
    db.add(snapshot)
    db.flush()
    return snapshot


def project_events(db, project):
    return db.scalars(select(VisibilityEvent).where(
        VisibilityEvent.organization_id == project.organization_id,
        VisibilityEvent.project_id == project.id,
    )).all()


def assert_events(db, project, current, previous, returned, expected):
    assert len(returned) == len(expected)
    returned_ids = {event.id for event in returned}
    db.expire_all()
    persisted = project_events(db, project)
    assert len(persisted) == len(expected)
    assert {event.id for event in persisted} == returned_ids
    assert {(event.event_type.value, event.subject, event.previous_value, event.current_value)
            for event in persisted} == set(expected)
    for event in persisted:
        assert event.current_snapshot_id == current.id
        assert event.previous_snapshot_id == (previous.id if previous is not None else None)
        assert event.platform == current.platform
        assert event.observed_at == current.captured_at
        assert event.determination == 'observed'


def test_build_snapshot_returns_none_for_run_without_observations(db_session, project):
    run = make_run(db_session, project)
    other = make_run(db_session, project)
    add_observation(db_session, other, 'success', SIGNALS)
    db_session.flush()

    assert build_snapshot(db_session, run=run) is None
    assert db_session.scalar(select(VisibilitySnapshot).where(
        VisibilitySnapshot.run_id == run.id,
    )) is None


def test_build_snapshot_counts_outcomes_and_only_usable_signals(db_session, project):
    run = make_run(db_session, project)
    add_observation(db_session, run, 'success', ('mentioned', 'recommended', 'url_present'))
    add_observation(db_session, run, 'partial', ('mentioned', 'cited', 'url_present'))
    for outcome in ('failed', 'unavailable', 'rate_limited', 'auth_required', 'not_configured'):
        add_observation(db_session, run, outcome, SIGNALS)
    db_session.flush()

    result = build_snapshot(db_session, run=run)

    assert result is not None
    snapshot_id = result.id
    db_session.expire_all()
    snapshot = db_session.scalars(select(VisibilitySnapshot).where(
        VisibilitySnapshot.run_id == run.id,
    )).one()
    assert snapshot.id == snapshot_id
    assert (snapshot.observations_total, snapshot.observations_tested,
            snapshot.observations_failed, snapshot.observations_unavailable) == (7, 2, 1, 4)
    assert tuple(getattr(snapshot, name) for name in COUNTS) == (2, 1, 1, 0, 2)
    for name in ('organization_id', 'project_id', 'platform', 'market', 'language',
                 'methodology_version', 'provider_name', 'provider_version'):
        assert getattr(snapshot, name) == getattr(run, name)


def test_detect_events_without_snapshot_leaves_event_log_empty(db_session, project):
    make_snapshot(db_session, project, 0, (1, 0, 0, 0, 0))

    assert detect_events(db_session, project_id=project.id,
                         organization_id=project.organization_id, snapshot=None) == []
    assert project_events(db_session, project) == []


def test_detect_events_first_observation_uses_tested_count(db_session, project):
    current = make_snapshot(db_session, project, 0, (1, 1, 1, 1, 1))

    returned = detect_events(db_session, project_id=project.id,
                             organization_id=project.organization_id, snapshot=current)

    assert_events(db_session, project, current, None, returned,
                  [('first_observed', 'project', None, '3')])


@pytest.mark.parametrize(('before', 'after', 'expected'), [
    pytest.param((0, 2, 0, 0, 2), (2, 1, 1, 1, 0), [
        ('mention_changed', 'mention_present', '0', '2'),
        ('citation_changed', 'citation_present', '2', '1'),
        ('recommendation_changed', 'recommendation_present', '0', '1'),
        ('product_appeared', 'product_present', '0', '1'),
        ('url_disappeared', 'url_present', '2', '0'),
    ], id='product-appears-url-disappears'),
    pytest.param((1, 1, 1, 2, 0), (1, 1, 1, 0, 2), [
        ('product_disappeared', 'product_present', '2', '0'),
        ('url_appeared', 'url_present', '0', '2'),
    ], id='product-disappears-url-appears'),
    pytest.param((1, 1, 1, 1, 2), (1, 1, 1, 2, 1), [], id='both-remain-present'),
    pytest.param((0, 0, 0, 0, 0), (0, 0, 0, 0, 0), [], id='unchanged-zeroes'),
])
def test_detect_events_compares_latest_snapshot_for_project_and_platform(
    db_session, project, before, after, expected,
):
    other_project = VisibilityProject(
        organization_id=project.organization_id, name='Unrelated visibility project',
    )
    db_session.add(other_project)
    db_session.flush()
    other_platform = next(platform for platform in VisibilityPlatform
                          if platform != VisibilityPlatform.CHATGPT)
    previous = make_snapshot(db_session, project, 1, before)
    make_snapshot(db_session, project, 0, (3, 3, 3, 3, 3))
    make_snapshot(db_session, other_project, 2, (3, 3, 3, 3, 3))
    make_snapshot(db_session, project, 2, (3, 3, 3, 3, 3), other_platform)
    current = make_snapshot(db_session, project, 3, after)

    returned = detect_events(db_session, project_id=project.id,
                             organization_id=project.organization_id, snapshot=current)

    assert_events(db_session, project, current, previous, returned, expected)
