from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.content_view_daily import ContentViewDaily
from app.models.enums import AccessDecision, ActorType, GeoResolutionMethod
from app.models.organization import Organization
from app.models.page_view import PageView
from app.models.site import Site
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










def test_rollup_with_site_id_writes_only_the_requested_site(db_session, organizations):
    org, _ = organizations
    requested = Site(organization_id=org, name='Requested site', domain='requested.example')
    sibling = Site(organization_id=org, name='Sibling site', domain='sibling.example')
    db_session.add_all([requested, sibling])
    db_session.flush()
    requested_id = requested.id

    _view(db_session, org, site_id=requested_id, dwell_ms=120)
    _view(db_session, org, site_id=requested_id, actor_type=ActorType.AI_CRAWLER, dwell_ms=30)
    _view(db_session, org, site_id=sibling.id, dwell_ms=700)
    _view(db_session, org, dwell_ms=900)
    db_session.flush()

    day = START.date()
    assert telemetry.rollup_day(
        db_session, organization_id=org, view_date=day, site_id=requested_id,
    ) == 1
    db_session.expire_all()
    rows = db_session.scalars(select(ContentViewDaily).where(
        ContentViewDaily.organization_id == org,
        ContentViewDaily.view_date == day,
    )).all()
    assert [(row.site_id, row.path) for row in rows] == [(requested_id, '/article')]
    row = rows[0]
    assert (row.total_views, row.human_views, row.ai_crawler_views) == (2, 1, 1)
    assert (row.dwell_ms_total, row.dwell_samples) == (150, 2)
