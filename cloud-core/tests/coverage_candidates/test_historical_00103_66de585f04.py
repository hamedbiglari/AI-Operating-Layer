from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.content_view_daily import ContentViewDaily
from app.models.enums import AccessDecision, ActorType, GeoResolutionMethod
from app.models.organization import Organization
from app.models.page_view import PageView
from app.schemas.telemetry import PageViewIngest
from app.services import telemetry_service as telemetry


START = datetime(2026, 1, 15, tzinfo=timezone.utc)
DAY = timedelta(days=1)
SECOND = timedelta(seconds=1)
GPTBOT = 'Mozilla/5.0 (compatible; GPTBot/1.2; +https://openai.com/gptbot)'


@pytest.fixture
def organizations(db_session):
    primary, neighbor = [
        Organization(name=name, slug=f'telemetry-{uuid4().hex}')
        for name in ('Telemetry primary', 'Telemetry neighbor')
    ]
    db_session.add_all([primary, neighbor])
    db_session.flush()
    return primary.id, neighbor.id


def _view(db, organization_id, **overrides):
    values = {
        'organization_id': organization_id,
        'event_key': uuid4().hex,
        'occurred_at': START,
        'path': '/article',
        'actor_type': ActorType.HUMAN,
        'geo_country': 'CA',
        'geo_method': GeoResolutionMethod.ADAPTER_REPORTED,
    }
    values.update(overrides)
    row = PageView(**values)
    db.add(row)
    return row


def _event(**overrides):
    values = {'event_key': uuid4().hex, 'path': '/article', 'occurred_at': START}
    values.update(overrides)
    return PageViewIngest(**values)


def test_list_page_views_filters_before_counting_and_paging(db_session, organizations):
    org, other = organizations
    bot = _event(user_agent=GPTBOT)
    result = telemetry.ingest_batch(db_session, organization_id=org, site_id=None, events=[bot])
    assert result.accepted == 1, result.errors
    agent_id = db_session.scalar(select(PageView.ai_agent_id).where(PageView.event_key == bot.event_key))
    assert agent_id is not None

    criteria = {
        'organization_id': org,
        'actor_type': ActorType.HUMAN,
        'path': '/article',
        'geo_country': 'CA',
        'agent_id': agent_id,
        'occurred_from': START,
        'occurred_to': START + DAY,
    }
    oldest = _view(db_session, org, ai_agent_id=agent_id)
    newest = _view(db_session, org, ai_agent_id=agent_id, occurred_at=START + SECOND)
    _view(db_session, org, ai_agent_id=agent_id, actor_type=ActorType.UNKNOWN)
    _view(db_session, org, ai_agent_id=agent_id, path='/article/related')
    _view(db_session, org, ai_agent_id=agent_id, geo_country='US')
    _view(db_session, org)
    _view(db_session, org, ai_agent_id=agent_id, occurred_at=START - SECOND)
    _view(db_session, org, ai_agent_id=agent_id, occurred_at=START + DAY)
    foreign = _view(db_session, other)
    db_session.flush()

    page, total = telemetry.list_page_views(db_session, **criteria, limit=1)
    assert total == 2
    assert [row.id for row in page] == [newest.id]
    page, total = telemetry.list_page_views(db_session, **criteria, limit=1, offset=1)
    assert total == 2
    assert [row.id for row in page] == [oldest.id]
    assert telemetry.list_page_views(db_session, **criteria, offset=2) == ([], 2)

    unfiltered, unfiltered_total = telemetry.list_page_views(db_session, organization_id=org)
    assert unfiltered_total == len(unfiltered) == 9
    assert foreign.id not in {row.id for row in unfiltered}


def test_list_content_stats_includes_both_dates_and_paginates_matches(db_session, organizations):
    org, other = organizations
    first_day = START.date()
    last_day = first_day + DAY
    entries = [
        (org, first_day, 'article', 3),
        (org, last_day, 'article', 8),
        (org, first_day - DAY, 'article', 30),
        (org, last_day + DAY, 'article', 40),
        (org, first_day, 'video', 50),
        (other, last_day, 'article', 60),
    ]
    for tenant, day, content_type, count in entries:
        db_session.add(ContentViewDaily(
            organization_id=tenant, view_date=day, path=f'/{content_type}',
            content_type=content_type, unknown_views=count, total_views=count,
        ))
    db_session.flush()

    filters = dict(organization_id=org, date_from=first_day, date_to=last_day, content_type='article')
    rows, total = telemetry.list_content_stats(db_session, **filters, limit=1)
    assert total == 2
    assert [(row.view_date, row.content_type, row.total_views) for row in rows] == [(last_day, 'article', 8)]
    rows, total = telemetry.list_content_stats(db_session, **filters, limit=1, offset=1)
    assert total == 2
    assert [(row.view_date, row.content_type, row.total_views) for row in rows] == [(first_day, 'article', 3)]
    assert telemetry.list_content_stats(db_session, **filters, offset=2) == ([], 2)
    assert telemetry.list_content_stats(db_session, **{**filters, 'content_type': 'audio'}) == ([], 0)


def test_ingest_rejects_missing_site_and_accepts_following_event(db_session, organizations):
    org, _ = organizations
    # Keep tenant setup outside the transaction that ingestion rolls back on rejection.
    db_session.commit()
    invalid = _event(site_id=uuid4())
    valid = _event(ip_address='192.0.2.42', dwell_ms=0)
    result = telemetry.ingest_batch(
        db_session, organization_id=org, site_id=None, events=[invalid, valid, valid],
    )
    assert (result.accepted, result.duplicates, result.rejected, result.agents_discovered) == (1, 1, 1, 0)
    assert result.errors == [f'{invalid.event_key}: IntegrityError']
    rows, total = telemetry.list_page_views(db_session, organization_id=org)
    assert total == 1
    assert [row.event_key for row in rows] == [valid.event_key]
    assert rows[0].actor_type == ActorType.UNKNOWN
    assert rows[0].ai_agent_id is None
    assert rows[0].geo_method == GeoResolutionMethod.NONE
    assert rows[0].geo_country is None
    assert rows[0].dwell_ms == 0
    assert rows[0].ip_truncated == '192.0.2.0/24'

    retry = telemetry.ingest_batch(db_session, organization_id=org, site_id=None, events=[valid])
    assert retry == telemetry.IngestResult(accepted=0, duplicates=1, rejected=0, agents_discovered=0, errors=[])
    assert telemetry.list_page_views(db_session, organization_id=org)[1] == 1


def test_rollup_updates_existing_null_site_group_in_place(db_session, organizations):
    org, other = organizations
    _view(db_session, org, dwell_ms=250, content_type='article')
    _view(db_session, org, occurred_at=START + DAY, dwell_ms=900)
    _view(db_session, other, dwell_ms=800)
    db_session.flush()
    day = START.date()
    assert telemetry.rollup_day(db_session, organization_id=org, view_date=day) == 1
    rows, total = telemetry.list_content_stats(db_session, organization_id=org)
    assert total == 1
    original = rows[0]
    original_id = original.id
    assert original.site_id is None
    assert (original.path, original.view_date, original.content_type) == ('/article', day, 'article')
    assert (original.total_views, original.human_views, original.dwell_ms_total, original.dwell_samples) == (1, 1, 250, 1)

    _view(db_session, org, occurred_at=START + SECOND, actor_type=ActorType.AI_USER_AGENT,
          geo_country='US', access_decision=AccessDecision.BLOCKED)
    db_session.flush()
    for _ in range(2):
        assert telemetry.rollup_day(db_session, organization_id=org, view_date=day) == 1
        db_session.expire_all()
        rows, total = telemetry.list_content_stats(db_session, organization_id=org)
        assert total == 1
        assert [row.id for row in rows] == [original_id]
        row = rows[0]
        assert (row.total_views, row.human_views, row.ai_answer_views, row.ai_crawler_views) == (2, 1, 1, 0)
        assert (row.blocked_views, row.dwell_ms_total, row.dwell_samples, row.distinct_countries) == (1, 250, 1, 2)


def test_retention_scopes_inclusive_expiry_and_preserves_prefix(db_session, organizations):
    org, other = organizations
    address = '192.0.2.42'
    prefix = '192.0.2.0/24'
    old = _view(db_session, org, ip_address=address, ip_truncated=prefix, ip_retained_until=START - SECOND)
    exact = _view(db_session, org, ip_address=address, ip_truncated=prefix, ip_retained_until=START)
    future = _view(db_session, org, ip_address=address, ip_truncated=prefix, ip_retained_until=START + SECOND)
    no_deadline = _view(db_session, org, ip_address=address, ip_truncated=prefix)
    already_null = _view(db_session, org, ip_truncated=prefix, ip_retained_until=START)
    foreign = _view(db_session, other, ip_address=address, ip_truncated=prefix, ip_retained_until=START)
    db_session.flush()

    assert telemetry.enforce_retention(db_session, organization_id=org, now=START) == 2
    db_session.expire_all()
    for row in (old, exact):
        assert (row.ip_address, row.ip_retained_until, row.ip_truncated) == (None, None, prefix)
    for row, deadline in ((future, START + SECOND), (no_deadline, None), (foreign, START)):
        assert (str(row.ip_address), row.ip_retained_until, row.ip_truncated) == (address, deadline, prefix)
    assert (already_null.ip_address, already_null.ip_retained_until, already_null.ip_truncated) == (None, START, prefix)
    assert telemetry.enforce_retention(db_session, organization_id=org, now=START) == 0
