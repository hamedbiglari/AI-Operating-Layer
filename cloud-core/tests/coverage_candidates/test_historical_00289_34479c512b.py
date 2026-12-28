from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.api.v1.synthesis import history
from app.models.knowledge_object import KnowledgeObject
from app.models.organization import Organization
from app.models.synthesis import SynthesisRun
from app.models.user import User
from app.schemas.common import PaginationParams, SortParams


@pytest.fixture
def synthesis_history_data(db_session):
    owner = Organization(name='History owner', slug=f'history-{uuid4().hex}')
    other = Organization(name='Other tenant', slug=f'history-{uuid4().hex}')
    db_session.add_all([owner, other])
    db_session.flush()

    primary = KnowledgeObject(
        organization_id=owner.id, canonical_name='Primary topic',
        slug='primary-topic', object_type='topic',
    )
    secondary = KnowledgeObject(
        organization_id=owner.id, canonical_name='Secondary topic',
        slug='secondary-topic', object_type='topic',
    )
    foreign = KnowledgeObject(
        organization_id=other.id, canonical_name='Foreign topic',
        slug='foreign-topic', object_type='topic',
    )
    db_session.add_all([primary, secondary, foreign])
    db_session.flush()

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = {}
    for index, (key, topic, status) in enumerate([
        ('primary_planned', primary, 'planned'),
        ('secondary_queued', secondary, 'queued'),
        ('primary_queued', primary, 'queued'),
        ('foreign_queued', foreign, 'queued'),
    ]):
        rows[key] = SynthesisRun(
            organization_id=topic.organization_id,
            knowledge_object_id=topic.id,
            status=status,
            task='Summarize the topic',
            prompt_version='v4.0',
            created_at=start + timedelta(minutes=index),
        )
    db_session.add_all(rows.values())
    db_session.flush()
    return User(organization_id=owner.id), primary.id, rows


@pytest.mark.parametrize(
    ('filter_by_topic', 'status', 'limit', 'offset', 'expected_total', 'expected_keys'),
    [
        (False, None, 10, 0, 3, ('primary_planned', 'secondary_queued', 'primary_queued')),
        (True, None, 10, 0, 2, ('primary_planned', 'primary_queued')),
        (False, 'queued', 1, 1, 2, ('primary_queued',)),
        (True, 'queued', 10, 0, 1, ('primary_queued',)),
        (True, 'completed', 10, 0, 0, ()),
    ],
    ids=['unfiltered', 'topic-only', 'status-with-pagination', 'both-filters', 'no-match'],
)
def test_history_filters_tenant_runs_before_pagination(
    db_session, synthesis_history_data, filter_by_topic, status, limit, offset,
    expected_total, expected_keys,
):
    user, topic_id, rows = synthesis_history_data

    page = history(
        knowledge_object_id=topic_id if filter_by_topic else None,
        status_=status,
        p=PaginationParams(limit=limit, offset=offset),
        sort=SortParams(sort_dir='asc'),
        user=user,
        db=db_session,
    )

    assert (page.total, page.limit, page.offset) == (expected_total, limit, offset)
    assert [(item['id'], item['knowledge_object_id'], item['status']) for item in page.items] == [
        (str(rows[key].id), str(rows[key].knowledge_object_id), rows[key].status)
        for key in expected_keys
    ]
