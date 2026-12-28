"""Regression coverage for chat conversation listing state validation and filtering."""
from types import SimpleNamespace
import uuid

import pytest
from fastapi import HTTPException

import app.api.v1.chat as chat


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one(self):
        return self._value


class _Scalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _RowsResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _Scalars(self._rows)


class _RecordingDb:
    def __init__(self, total, rows):
        self._results = [_ScalarResult(total), _RowsResult(rows)]
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        return self._results.pop(0)


def _user():
    return SimpleNamespace(id=uuid.uuid4(), organization_id=uuid.uuid4())


def _pagination():
    return SimpleNamespace(limit=10, offset=0)


def test_list_conversations_rejects_unknown_state():
    db = _RecordingDb(total=0, rows=[])

    with pytest.raises(HTTPException) as exc:
        chat.list_conversations(
            p=_pagination(),
            sort=None,
            state="not-a-valid-conversation-state",
            q=None,
            user=_user(),
            db=db,
        )

    assert exc.value.status_code == 422
    assert "state must be one of" in exc.value.detail
    assert db.statements == []


def test_list_conversations_filters_by_state(monkeypatch):
    monkeypatch.setattr(chat, "apply_sort", lambda statement, *_args, **_kwargs: statement)
    user = _user()
    db = _RecordingDb(total=0, rows=[])

    result = chat.list_conversations(
        p=_pagination(),
        sort=None,
        state="archived",
        q=None,
        user=user,
        db=db,
    )

    assert result.total == 0
    assert result.items == []
    assert result.limit == 10
    assert result.offset == 0
    assert len(db.statements) == 2

    count_sql = str(db.statements[0])
    assert "conversations.organization_id" in count_sql
    assert "conversations.user_id" in count_sql
    assert "conversations.state" in count_sql

    list_statement = db.statements[1]
    list_sql = str(list_statement)
    assert "conversations.state" in list_sql

    compiled = list_statement.compile()
    assert "archived" in compiled.params.values()
    assert user.organization_id in compiled.params.values()
    assert user.id in compiled.params.values()
