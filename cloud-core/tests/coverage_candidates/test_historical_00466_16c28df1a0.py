"""Regression tests for knowledge_json_representation."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1 import knowledge as knowledge_api


@pytest.fixture
def call_context():
    return SimpleNamespace(
        knowledge_object_id=uuid4(),
        current_user=SimpleNamespace(organization_id=uuid4(), id=uuid4()),
        db=MagicMock(name="db"),
    )


def _patch_collaborators(monkeypatch, *, representation):
    lookup = MagicMock(
        name="get_knowledge_object_or_404",
        return_value=object(),
    )
    to_json = MagicMock(name="to_json", return_value=representation)
    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "get_knowledge_object_or_404",
        lookup,
    )
    monkeypatch.setattr(
        knowledge_api.knowledge_representation,
        "to_json",
        to_json,
    )
    return lookup, to_json


def test_returns_structured_representation(call_context, monkeypatch):
    payload = {
        "id": str(call_context.knowledge_object_id),
        "coverage": {"status": "complete"},
    }
    lookup, to_json = _patch_collaborators(
        monkeypatch,
        representation=payload,
    )

    result = knowledge_api.knowledge_json_representation(
        knowledge_object_id=call_context.knowledge_object_id,
        current_user=call_context.current_user,
        db=call_context.db,
    )

    assert result is payload
    assert result["coverage"] == {"status": "complete"}
    lookup.assert_called_once_with(
        call_context.db,
        object_id=call_context.knowledge_object_id,
        organization_id=call_context.current_user.organization_id,
        user_id=call_context.current_user.id,
    )
    to_json.assert_called_once_with(
        call_context.db,
        knowledge_object_id=call_context.knowledge_object_id,
        organization_id=call_context.current_user.organization_id,
    )


def test_none_representation_raises_not_found(call_context, monkeypatch):
    lookup, to_json = _patch_collaborators(
        monkeypatch,
        representation=None,
    )

    with pytest.raises(HTTPException) as exc_info:
        knowledge_api.knowledge_json_representation(
            knowledge_object_id=call_context.knowledge_object_id,
            current_user=call_context.current_user,
            db=call_context.db,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge object not found"
    lookup.assert_called_once_with(
        call_context.db,
        object_id=call_context.knowledge_object_id,
        organization_id=call_context.current_user.organization_id,
        user_id=call_context.current_user.id,
    )
    to_json.assert_called_once_with(
        call_context.db,
        knowledge_object_id=call_context.knowledge_object_id,
        organization_id=call_context.current_user.organization_id,
    )
