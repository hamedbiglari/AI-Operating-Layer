"""Regression tests for private chat upload validation branches."""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.api.v1.chat as chat_api
from app.api.v1.chat import MAX_PRIVATE_UPLOAD_BYTES, MAX_PRIVATE_UPLOADS_PER_CONVERSATION


class _Upload:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            return self._data
        return self._data[:size]


class _CountDb:
    def __init__(self, count: int = 0):
        self.count = count
        self.added = []
        self.committed = False

    def scalar(self, _statement):
        return self.count

    def add(self, value):
        self.added.append(value)

    def commit(self):
        self.committed = True


def _invoke_upload(monkeypatch, *, data: bytes, count: int = 0, filename: str = "file.txt", db=None):
    user = SimpleNamespace(id=uuid.uuid4(), organization_id=uuid.uuid4())
    conversation_id = uuid.uuid4()
    conversation = SimpleNamespace(id=conversation_id, organization_id=user.organization_id)

    monkeypatch.setattr(chat_api, "_mine", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(chat_api.svc, "get_conversation", lambda *_args, **_kwargs: conversation)

    if db is None:
        db = _CountDb(count)

    return asyncio.run(
        chat_api.upload_private_file(
            conversation_id,
            _Upload(filename, data),
            user,
            db,
        )
    )


def test_upload_private_file_rejects_empty_upload(monkeypatch):
    db = _CountDb()

    with pytest.raises(HTTPException) as exc:
        _invoke_upload(monkeypatch, data=b"", db=db)

    assert exc.value.status_code == 422
    assert exc.value.detail == "The upload is empty."
    assert db.added == []
    assert db.committed is False


def test_upload_private_file_rejects_oversized_upload(monkeypatch):
    db = _CountDb()

    with pytest.raises(HTTPException) as exc:
        _invoke_upload(
            monkeypatch,
            data=b"x" * (MAX_PRIVATE_UPLOAD_BYTES + 1),
            filename="large.bin",
            db=db,
        )

    assert exc.value.status_code == 413
    assert exc.value.detail == "Private files may be up to 5 MiB."
    assert db.added == []
    assert db.committed is False


def test_upload_private_file_rejects_upload_over_conversation_limit(monkeypatch):
    db = _CountDb(count=MAX_PRIVATE_UPLOADS_PER_CONVERSATION)

    with pytest.raises(HTTPException) as exc:
        _invoke_upload(
            monkeypatch,
            data=b"overflow",
            filename="overflow.txt",
            db=db,
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == "This conversation already has 10 private files."
    assert db.added == []
    assert db.committed is False
