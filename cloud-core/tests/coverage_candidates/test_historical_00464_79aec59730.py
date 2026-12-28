"""Regression tests for knowledge object creation endpoint behavior."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1 import knowledge as knowledge_api


@pytest.fixture
def actor():
    return SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
    )


@pytest.fixture
def payload():
    return SimpleNamespace(
        canonical_name="Distributed Consensus",
        slug="distributed-consensus",
        object_type="concept",
        description="Knowledge object used for regression coverage.",
        language="en",
        confidence=0.91,
    )


def test_create_knowledge_object_delegates_to_service(monkeypatch, actor, payload):
    db = object()
    created = object()
    captured = {}

    def fake_create(db_arg, **kwargs):
        captured["db"] = db_arg
        captured.update(kwargs)
        return created

    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "create_knowledge_object",
        fake_create,
    )

    result = knowledge_api.create_knowledge_object(
        payload=payload,
        reject_equivalent=False,
        current_user=actor,
        db=db,
    )

    assert result is created
    assert captured == {
        "db": db,
        "organization_id": actor.organization_id,
        "canonical_name": payload.canonical_name,
        "slug": payload.slug,
        "object_type": payload.object_type,
        "description": payload.description,
        "language": payload.language,
        "confidence": payload.confidence,
        "actor_user_id": actor.id,
    }


def test_create_knowledge_object_maps_slug_conflict_to_409(
    monkeypatch, actor, payload
):
    db = object()
    conflict_error = BaseException.__new__(
        knowledge_api.knowledge_service.SlugConflictError
    )

    def raise_conflict(*args, **kwargs):
        raise conflict_error

    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "create_knowledge_object",
        raise_conflict,
    )

    with pytest.raises(HTTPException) as exc_info:
        knowledge_api.create_knowledge_object(
            payload=payload,
            reject_equivalent=False,
            current_user=actor,
            db=db,
        )

    assert exc_info.value.status_code == 409
    assert (
        exc_info.value.detail
        == "A knowledge object with this slug already exists"
    )
    assert exc_info.value.__suppress_context__ is True
