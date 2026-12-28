'''Regression tests for keyword_service.import_rows rejection branches.'''
from __future__ import annotations

import inspect
import uuid
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ai_center import KnowledgeKeyword
from app.models.knowledge_object import KnowledgeObject
from app.services.keyword_service import MAX_IMPORT_ROWS, import_rows


def _post(client: TestClient, path: str, org: dict, body, ok=(200, 201)):
    response = client.post(f'/api/v1{path}', json=body, headers=org['headers'])
    assert response.status_code in ok, f'{path}: {response.status_code} {response.text[:300]}'
    return response


def _ko(client: TestClient, org: dict):
    return _post(
        client,
        '/knowledge',
        org,
        {'canonical_name': f'KO {uuid.uuid4().hex[:8]}', 'object_type': 'ingredient'},
    ).json()


def _db_session(client: TestClient) -> Session:
    app = getattr(client, 'app', None)
    overrides = getattr(app, 'dependency_overrides', {}) if app is not None else {}
    for override in overrides.values():
        if not callable(override):
            continue
        try:
            candidate = override()
        except TypeError:
            continue
        if inspect.isgenerator(candidate):
            yielded = next(candidate)
            if isinstance(yielded, Session):
                return yielded
            candidate.close()
        elif isinstance(candidate, Session):
            return candidate
    raise AssertionError('TestClient did not expose a SQLAlchemy session dependency')


def _organization_id(db: Session, ko_id: UUID) -> UUID:
    return db.execute(
        select(KnowledgeObject.organization_id).where(KnowledgeObject.id == ko_id)
    ).scalar_one()


def _keywords(db: Session, organization_id: UUID, ko_id: UUID) -> list[str]:
    return sorted(
        db.execute(
            select(KnowledgeKeyword.keyword).where(
                KnowledgeKeyword.organization_id == organization_id,
                KnowledgeKeyword.knowledge_object_id == ko_id,
            )
        ).scalars().all()
    )


def test_import_rows_rejects_more_than_max_rows(client: TestClient, register_org) -> None:
    org = register_org()
    ko = _ko(client, org)
    ko_id = UUID(ko['id'])
    db = _db_session(client)
    organization_id = _organization_id(db, ko_id)
    rows = [{'keyword': f'bulk-{index}'} for index in range(MAX_IMPORT_ROWS + 1)]

    with pytest.raises(HTTPException) as exc_info:
        import_rows(
            db,
            organization_id=organization_id,
            ko_id=ko_id,
            rows=rows,
            source='manual',
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == f'At most {MAX_IMPORT_ROWS} rows per import'
    assert _keywords(db, organization_id, ko_id) == []


def test_import_rows_rejects_keyword_longer_than_500_and_keeps_valid_rows(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ko = _ko(client, org)
    ko_id = UUID(ko['id'])
    db = _db_session(client)
    organization_id = _organization_id(db, ko_id)
    rows = [
        {'keyword': 'x' * 501, 'type': 'primary'},
        {'keyword': 'valid keyword', 'type': 'primary'},
    ]

    result = import_rows(
        db,
        organization_id=organization_id,
        ko_id=ko_id,
        rows=rows,
        source='manual',
    )

    assert result['received'] == 2
    assert result['inserted'] == 1
    assert result['duplicates'] == 0
    assert result['rejected'] == [
        {'row': 1, 'reason': 'longer than 500 characters'}
    ]
    assert _keywords(db, organization_id, ko_id) == ['valid keyword']


def test_import_rows_rejects_unknown_keyword_type_and_keeps_valid_rows(
    client: TestClient, register_org
) -> None:
    org = register_org()
    ko = _ko(client, org)
    ko_id = UUID(ko['id'])
    db = _db_session(client)
    organization_id = _organization_id(db, ko_id)
    rows = [
        {'keyword': 'bad kind keyword', 'type': 'not_a_real_kind'},
        {'keyword': 'good kind keyword', 'type': 'primary'},
    ]

    result = import_rows(
        db,
        organization_id=organization_id,
        ko_id=ko_id,
        rows=rows,
        source='manual',
    )

    assert result['received'] == 2
    assert result['inserted'] == 1
    assert result['duplicates'] == 0
    assert result['rejected'] == [
        {'row': 1, 'reason': "unknown type 'not_a_real_kind'"}
    ]
    assert _keywords(db, organization_id, ko_id) == ['good kind keyword']
