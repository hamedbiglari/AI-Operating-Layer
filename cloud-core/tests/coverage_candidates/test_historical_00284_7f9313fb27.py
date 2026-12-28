"""Regression tests for PATCH /api/v1/chat/conversations/{id} rename."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.api.v1 import chat
from app.api.v1.chat import ConversationPatch, rename_conversation


class _Conversation:
    def __init__(self, conversation_id, title):
        self.id = conversation_id
        self.title = title


class _Session:
    def __init__(self):
        self.operations = []
        self.refreshed = []

    def commit(self):
        self.operations.append("commit")

    def refresh(self, instance):
        self.operations.append("refresh")
        self.refreshed.append(instance)


def _patch_context(monkeypatch, conversation, db):
    calls = {}

    def mine(db_arg, user_arg, conversation_id):
        calls["mine"] = (db_arg, user_arg, conversation_id)
        return conversation

    def conversation_out(convo):
        calls["serialized"] = convo
        db.operations.append("serialize")
        return {"id": str(convo.id), "title": convo.title}

    monkeypatch.setattr(chat, "_mine", mine)
    monkeypatch.setattr(chat.svc, "conversation_out", conversation_out)
    return calls


def test_rename_conversation_persists_title_and_returns_representation(monkeypatch):
    user = object()
    db = _Session()
    conversation_id = uuid4()
    conversation = _Conversation(conversation_id, "Original title")
    calls = _patch_context(monkeypatch, conversation, db)

    result = rename_conversation(
        conversation_id,
        ConversationPatch(title="Renamed conversation"),
        user=user,
        db=db,
    )

    assert calls["mine"] == (db, user, conversation_id)
    assert conversation.title == "Renamed conversation"
    assert db.operations == ["commit", "refresh", "serialize"]
    assert db.refreshed == [conversation]
    assert calls["serialized"] is conversation
    assert result == {"id": str(conversation_id), "title": "Renamed conversation"}


@pytest.mark.parametrize(("new_title", "expected"), [("", None), (None, None)])
def test_rename_conversation_empty_title_clears_stored_title(monkeypatch, new_title, expected):
    user = object()
    db = _Session()
    conversation_id = uuid4()
    conversation = _Conversation(conversation_id, "Title to clear")
    calls = _patch_context(monkeypatch, conversation, db)

    result = rename_conversation(
        conversation_id,
        ConversationPatch(title=new_title),
        user=user,
        db=db,
    )

    assert calls["mine"] == (db, user, conversation_id)
    assert conversation.title is expected
    assert db.operations == ["commit", "refresh", "serialize"]
    assert db.refreshed == [conversation]
    assert calls["serialized"] is conversation
    assert result == {"id": str(conversation_id), "title": expected}
