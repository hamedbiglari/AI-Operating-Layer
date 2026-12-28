from __future__ import annotations

import logging
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.v1.workspace import ParseRequest, _dispatch, parse


def test_dispatch_enqueues_command_id_and_version(monkeypatch):
    from app.workers import tasks

    calls = []
    monkeypatch.setattr(tasks.execute_workspace_command, "delay", lambda *args: calls.append(args))
    command_id = uuid4()

    _dispatch(SimpleNamespace(id=command_id), 4)

    assert calls == [(str(command_id), 4)]


def test_dispatch_swallows_broker_error_and_logs_warning(monkeypatch, caplog):
    from app.workers import tasks

    command_id = uuid4()

    def fail(*_args):
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(tasks.execute_workspace_command, "delay", fail)
    with caplog.at_level(logging.WARNING, logger="app.api.v1.workspace"):
        result = _dispatch(SimpleNamespace(id=command_id), 9)

    assert result is None
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert str(command_id) in caplog.records[0].getMessage()
    assert "v9" in caplog.records[0].getMessage()
    assert "broker unavailable" in caplog.records[0].getMessage()


def test_parse_returns_service_proposal_for_request_text():
    result = parse(ParseRequest(text="Show claims derived from page 37."))

    assert result["intent"] == "claims_from_page"
    assert result["hints"]["page"] == 37


def test_parse_request_rejects_text_over_maximum_length():
    with pytest.raises(ValidationError):
        ParseRequest(text="x" * 20001)
