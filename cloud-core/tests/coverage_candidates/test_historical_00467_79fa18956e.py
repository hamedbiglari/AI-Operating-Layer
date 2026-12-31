import json
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, status

from app.api.v1 import knowledge as knowledge_api


@pytest.fixture
def current_user():
    return SimpleNamespace(id=uuid4(), organization_id=uuid4())


@pytest.fixture
def db():
    return MagicMock()


def test_knowledge_json_ld_raises_404_when_representation_is_missing(
    monkeypatch, db, current_user
):
    knowledge_object_id = uuid4()
    lookup = MagicMock(return_value=object())
    to_json_ld = MagicMock(return_value=None)

    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "get_knowledge_object_or_404",
        lookup,
    )
    monkeypatch.setattr(
        knowledge_api.knowledge_representation,
        "to_json_ld",
        to_json_ld,
    )

    with pytest.raises(HTTPException) as exc_info:
        knowledge_api.knowledge_json_ld(
            knowledge_object_id,
            current_user=current_user,
            db=db,
        )

    assert exc_info.value.status_code == status.HTTP_404_NOT_FOUND
    assert exc_info.value.detail == "Knowledge object not found"
    lookup.assert_called_once_with(
        db,
        object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
    )
    to_json_ld.assert_called_once_with(
        db,
        knowledge_object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
    )


def test_knowledge_json_ld_returns_jsonld_response(monkeypatch, db, current_user):
    knowledge_object_id = uuid4()
    document = {
        "@context": "https://schema.org",
        "@type": "CreativeWork",
        "name": "Café",
        "claims": [{"text": "Evidence-backed claim"}],
    }
    lookup = MagicMock(return_value=object())
    to_json_ld = MagicMock(return_value=document)

    monkeypatch.setattr(
        knowledge_api.knowledge_service,
        "get_knowledge_object_or_404",
        lookup,
    )
    monkeypatch.setattr(
        knowledge_api.knowledge_representation,
        "to_json_ld",
        to_json_ld,
    )

    response = knowledge_api.knowledge_json_ld(
        knowledge_object_id,
        current_user=current_user,
        db=db,
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.media_type == "application/ld+json"
    assert json.loads(response.body.decode("utf-8")) == document
    assert b"Caf\xc3\xa9" in response.body
    lookup.assert_called_once_with(
        db,
        object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
    )
    to_json_ld.assert_called_once_with(
        db,
        knowledge_object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
    )
