"""Regression coverage for chat_service._open_research_request missing branches."""
from __future__ import annotations

import logging
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.conversation import ConversationResearchRequest
from app.services import chat_service as svc
from app.services import knowledge_gap_service


class _FakeSession:
    """Minimal session capturing the research request without touching a database."""

    def __init__(self) -> None:
        self.added = []

    def add(self, obj) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()


def _conversation(*, knowledge_object_id=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        knowledge_object_id=knowledge_object_id,
    )


def test_open_research_request_skips_gap_when_no_topic_is_pinned(monkeypatch):
    convo = _conversation(knowledge_object_id=uuid.uuid4())
    topic_ids = [uuid.uuid4(), uuid.uuid4()]
    db = _FakeSession()
    audit_calls = []

    def _unexpected_gap(*args, **kwargs):
        raise AssertionError("knowledge gap must not be created without a pinned topic")

    def _capture_audit(db_arg, **kwargs):
        audit_calls.append((db_arg, kwargs))

    monkeypatch.setattr(knowledge_gap_service, "create_knowledge_gap", _unexpected_gap)
    monkeypatch.setattr(svc, "record_audit_log", _capture_audit)

    req = svc._open_research_request(
        db,
        convo,
        SimpleNamespace(id=uuid.uuid4()),
        SimpleNamespace(id=uuid.uuid4()),
        mode="preauthorized",
        question="What supports the claim?",
        terms=["claim"],
        topic_ids=topic_ids,
    )

    assert isinstance(req, ConversationResearchRequest)
    assert req.knowledge_object_id is None
    assert req.knowledge_gap_id is None
    assert req.state == "approved"
    assert req.authorization_basis == "preauthorized"
    assert req.decided_by_user_id == convo.user_id
    assert req.decided_at is not None
    assert req.proposed_scope["terms"] == ["claim"]
    assert req.proposed_scope["knowledge_object_ids"] == [str(t) for t in topic_ids]
    assert len(audit_calls) == 1
    assert audit_calls[0][1]["action"] == "chat.research_requested"
    assert audit_calls[0][1]["resource_id"] == req.id


def test_open_research_request_swallows_gap_creation_http_error_and_warns(
    monkeypatch, caplog
):
    topic_id = uuid.uuid4()
    convo = _conversation(knowledge_object_id=topic_id)
    db = _FakeSession()
    gap_calls = []
    audit_calls = []

    def _raise_http_error(*args, **kwargs):
        gap_calls.append((args, kwargs))
        raise HTTPException(status_code=404, detail="topic vanished")

    def _capture_audit(db_arg, **kwargs):
        audit_calls.append((db_arg, kwargs))

    monkeypatch.setattr(knowledge_gap_service, "create_knowledge_gap", _raise_http_error)
    monkeypatch.setattr(svc, "record_audit_log", _capture_audit)

    with caplog.at_level(logging.WARNING, logger=svc.__name__):
        req = svc._open_research_request(
            db,
            convo,
            SimpleNamespace(id=uuid.uuid4()),
            SimpleNamespace(id=uuid.uuid4()),
            mode="pending_approval",
            question="What supports the claim?",
            terms=["claim"],
            topic_ids=[topic_id],
        )

    assert isinstance(req, ConversationResearchRequest)
    assert req.knowledge_object_id == topic_id
    assert req.knowledge_gap_id is None
    assert req.state == "pending_approval"
    assert req.authorization_basis is None
    assert req.decided_at is None
    assert req.decided_by_user_id is None
    assert len(gap_calls) == 1
    assert gap_calls[0][1]["knowledge_object_id"] == topic_id
    assert gap_calls[0][1]["commit"] is False
    assert len(audit_calls) == 1
    assert audit_calls[0][1]["action"] == "chat.research_requested"
    assert audit_calls[0][1]["resource_id"] == req.id
    assert str(convo.id) in caplog.text
