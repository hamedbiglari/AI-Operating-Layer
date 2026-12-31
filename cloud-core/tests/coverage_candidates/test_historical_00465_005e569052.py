"""Regression tests for GET /knowledge/{knowledge_object_id}/markdown."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.responses import PlainTextResponse

import app.api.v1.knowledge as knowledge_api


@pytest.fixture
def actor():
    return SimpleNamespace(id=uuid4(), organization_id=uuid4())


@pytest.fixture
def db():
    return MagicMock()


def test_markdown_returns_404_when_representation_is_missing(monkeypatch, actor, db):
    object_id = uuid4()
    lookup = MagicMock(return_value=object())
    render = MagicMock(return_value=None)

    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "get_knowledge_object_or_404",
        lookup,
    )
    monkeypatch.setattr(
        knowledge_api.knowledge_representation,
        "to_markdown",
        render,
    )

    with pytest.raises(HTTPException) as exc_info:
        knowledge_api.knowledge_markdown(
            object_id,
            current_user=actor,
            db=db,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge object not found"
    lookup.assert_called_once_with(
        db,
        object_id=object_id,
        organization_id=actor.organization_id,
        user_id=actor.id,
    )
    render.assert_called_once_with(
        db,
        knowledge_object_id=object_id,
        organization_id=actor.organization_id,
    )
    db.commit.assert_not_called()
    db.rollback.assert_not_called()


@pytest.mark.parametrize("markdown", ["# Canonical\n", ""])
def test_markdown_returns_canonical_plain_text(
    monkeypatch,
    actor,
    db,
    markdown,
):
    object_id = uuid4()
    lookup = MagicMock(return_value=object())
    render = MagicMock(return_value=markdown)

    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "get_knowledge_object_or_404",
        lookup,
    )
    monkeypatch.setattr(
        knowledge_api.knowledge_representation,
        "to_markdown",
        render,
    )

    response = knowledge_api.knowledge_markdown(
        object_id,
        current_user=actor,
        db=db,
    )

    assert isinstance(response, PlainTextResponse)
    assert response.status_code == 200
    assert response.body == markdown.encode("utf-8")
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    lookup.assert_called_once_with(
        db,
        object_id=object_id,
        organization_id=actor.organization_id,
        user_id=actor.id,
    )
    render.assert_called_once_with(
        db,
        knowledge_object_id=object_id,
        organization_id=actor.organization_id,
    )
    db.commit.assert_not_called()
    db.rollback.assert_not_called()
