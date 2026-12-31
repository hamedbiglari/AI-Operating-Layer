"""Regression tests for provider credential decryption failures."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import KnowledgeWebSearchCredential
from app.services import knowledge_web_search_service as search


def _organization_id(client, db_session, register_org):
    account = register_org()
    response = client.post(
        "/api/v1/knowledge",
        headers=account["headers"],
        json={"canonical_name": "Credential regression topic", "object_type": "topic"},
    )
    assert response.status_code == 201, response.text
    knowledge = db_session.get(KnowledgeObject, uuid.UUID(response.json()["id"]))
    assert knowledge is not None
    return knowledge.organization_id


def test_decrypt_provider_key_rejects_unconfigured_organization(
    client, db_session, register_org
):
    organization_id = _organization_id(client, db_session, register_org)

    with pytest.raises(HTTPException) as caught:
        search._decrypt_provider_key(db_session, organization_id)

    assert caught.value.status_code == 503
    assert caught.value.detail == "Online source search is not configured by an administrator"


def test_decrypt_provider_key_maps_missing_server_key_to_503(
    client, db_session, register_org, monkeypatch
):
    organization_id = _organization_id(client, db_session, register_org)
    db_session.add(
        KnowledgeWebSearchCredential(
            organization_id=organization_id,
            provider="brave",
            credential_ciphertext="encrypted-fixture",
            credential_last4="cret",
        )
    )
    db_session.flush()

    def missing_server_key(_ciphertext):
        raise search.credential_crypto.CredentialKeyMissing()

    monkeypatch.setattr(search.credential_crypto, "decrypt", missing_server_key)

    with pytest.raises(HTTPException) as caught:
        search._decrypt_provider_key(db_session, organization_id)

    assert caught.value.status_code == 503
    assert caught.value.detail == (
        "The stored search credential cannot be decrypted with the configured server key"
    )
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True
