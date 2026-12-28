"""Regression coverage for GET /chat/research-requests/{request_id}."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.api.v1 import chat
from app.services import chat_service as svc


def test_read_research_request_returns_serialized_request(monkeypatch):
    request_id = uuid.uuid4()
    organization_id = uuid.uuid4()
    user_id = uuid.uuid4()
    user = SimpleNamespace(organization_id=organization_id, id=user_id)
    db = object()
    research_request = object()
    calls = {}

    def fake_get_research_request(db_arg, *, organization_id, user_id, request_id):
        calls["get"] = {
            "db": db_arg,
            "organization_id": organization_id,
            "user_id": user_id,
            "request_id": request_id,
        }
        return research_request

    expected = {
        "id": str(request_id),
        "status": "pending",
        "question": "Which evidence supports the claim?",
    }

    def fake_request_out(req):
        calls["out"] = req
        return expected

    monkeypatch.setattr(svc, "get_research_request", fake_get_research_request)
    monkeypatch.setattr(svc, "request_out", fake_request_out)

    result = chat.read_research_request(request_id, user=user, db=db)

    assert result is expected
    assert calls["get"] == {
        "db": db,
        "organization_id": organization_id,
        "user_id": user_id,
        "request_id": request_id,
    }
    assert calls["out"] is research_request
