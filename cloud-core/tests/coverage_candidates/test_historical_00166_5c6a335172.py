"""Regression tests for Memory Center search filters and sort validation."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.services import ai_memory_service as mem
from app.services import memory_center_service

M = '/api/v1/memory'


def _org_id(org):
    return uuid.UUID(str(org['organization']['id']))


def _write(db, org, job_key, content, *, created_at=None):
    item = mem.write(
        db,
        organization_id=_org_id(org),
        job_key=job_key,
        kind='intermediate_finding',
        content=content,
        created_by='tester',
        commit=False,
    )
    if created_at is not None:
        item.created_at = created_at
    return item


def test_search_rejects_unsupported_sort_before_querying(db_session):
    with pytest.raises(HTTPException) as exc_info:
        memory_center_service.search(
            db_session,
            organization_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            q=None,
            kind=None,
            job_key=None,
            knowledge_object_id=None,
            created_from=None,
            created_to=None,
            latest_only=False,
            sort='content',
            direction='desc',
            limit=10,
            offset=0,
        )
    assert exc_info.value.status_code == 422
    assert 'sort must be created_at, job_key, kind or version' in exc_info.value.detail


def test_search_filters_by_knowledge_object_and_inclusive_created_window(client, db_session, register_org):
    org = register_org()
    t1 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)

    m1 = _write(db_session, org, 'job-a-1', {'value': 1}, created_at=t1)
    m2 = _write(db_session, org, 'job-a-2', {'value': 2}, created_at=t2)
    m3 = _write(db_session, org, 'job-b-1', {'value': 3}, created_at=t3)
    db_session.flush()

    unknown_ko = uuid.uuid4()
    by_ko = client.get(f'{M}/search?knowledge_object_id={unknown_ko}&limit=50', headers=org['headers'])
    assert by_ko.status_code == 200
    assert by_ko.json()['total'] == 0

    from_t2 = client.get(f'{M}/search?created_from=2026-02-01T12:00:00%2B00:00&limit=50', headers=org['headers'])
    assert from_t2.status_code == 200
    assert from_t2.json()['total'] == 2
    assert {item['id'] for item in from_t2.json()['items']} == {str(m2.id), str(m3.id)}

    to_t2 = client.get(f'{M}/search?created_to=2026-02-01T12:00:00%2B00:00&limit=50', headers=org['headers'])
    assert to_t2.status_code == 200
    assert to_t2.json()['total'] == 2
    assert {item['id'] for item in to_t2.json()['items']} == {str(m1.id), str(m2.id)}

    combined = client.get(
        f'{M}/search?knowledge_object_id={unknown_ko}&created_from=2026-02-01T12:00:00%2B00:00&created_to=2026-03-01T12:00:00%2B00:00&limit=50',
        headers=org['headers'],
    )
    assert combined.status_code == 200
    assert combined.json()['total'] == 0
