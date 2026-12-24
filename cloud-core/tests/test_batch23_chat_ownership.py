"""Batch 23 authorization-branch coverage for chat ownership helpers."""
import uuid

import pytest
from fastapi import HTTPException

from app.security import chat_ownership


class _Scalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _Result:
    def __init__(self, scalar=None, rows=None):
        self.scalar_value = scalar
        self.scalars_value = _Scalars(rows or [])

    def scalar_one_or_none(self):
        return self.scalar_value

    def first(self):
        return self.scalar_value

    def scalars(self):
        return self.scalars_value


class _Db:
    def __init__(self, results):
        self.results = list(results)
        self.index = 0

    def execute(self, _statement):
        result = self.results[self.index]
        self.index += 1
        return result


def test_memory_chat_stage_requires_matching_chat_job() -> None:
    job = type("Job", (), {"stage": "research", "created_by_user_id": None})()
    db = _Db([_Result(scalar=job)])
    with pytest.raises(HTTPException) as exc:
        chat_ownership.require_memory_job_owner(
            db, organization_id=uuid.uuid4(), job_key="key", user_id=uuid.uuid4(), memory_stage="chat"
        )
    assert exc.value.status_code == 404


def test_orphan_chat_memory_is_hidden_when_job_is_missing() -> None:
    db = _Db([_Result(scalar=None), _Result(scalar=("memory-id",))])
    with pytest.raises(HTTPException) as exc:
        chat_ownership.require_memory_job_owner(
            db, organization_id=uuid.uuid4(), job_key="key", user_id=uuid.uuid4()
        )
    assert exc.value.status_code == 404


def test_chat_project_owner_rejects_other_chat_owner() -> None:
    project = type("Project", (), {})()
    db = _Db([_Result(scalar=project), _Result(rows=[uuid.uuid4(), uuid.uuid4()])])
    with pytest.raises(HTTPException) as exc:
        chat_ownership.require_chat_project_owner(
            db, organization_id=uuid.uuid4(), project_id=uuid.uuid4(), user_id=uuid.uuid4()
        )
    assert exc.value.status_code == 404


def test_chat_gap_owner_rejects_other_chat_owner() -> None:
    gap = type("Gap", (), {})()
    db = _Db([_Result(scalar=gap), _Result(rows=[uuid.uuid4()])])
    with pytest.raises(HTTPException) as exc:
        chat_ownership.require_chat_gap_owner(
            db, organization_id=uuid.uuid4(), gap_id=uuid.uuid4(), user_id=uuid.uuid4()
        )
    assert exc.value.status_code == 404
