"""Regression tests for AI Center adapter_for credential handling."""
from __future__ import annotations

import uuid

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.core.config import settings
from app.integrations.llm.anthropic import AnthropicAdapter
from app.models.ai_center import AIProviderAccount
from app.services import ai_center_service

B = "/api/v1/ai-center"
SECRET = "sk-test-NOT-REAL-adapter-for-0001"


@pytest.fixture(autouse=True)
def cred_key(monkeypatch):
    monkeypatch.setattr(settings, "AI_CREDENTIAL_KEY", SecretStr(Fernet.generate_key().decode()))


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def mk_provider(client, headers, *, name="Anthropic", adapter_key="anthropic"):
    response = client.post(
        f"{B}/providers",
        headers=headers,
        json={"name": name, "adapter_key": adapter_key, "official_url": "https://example.com"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def mk_account(client, headers, provider_id, label, *, with_credential=True):
    response = client.post(
        f"{B}/accounts",
        headers=headers,
        json={"provider_id": provider_id, "label": label},
    )
    assert response.status_code == 201, response.text
    account = response.json()
    if with_credential:
        credential_response = client.put(
            f"{B}/accounts/{account['id']}/credential",
            headers=headers,
            json={"secret": SECRET + label},
        )
        assert credential_response.status_code == 200, credential_response.text
    return account


def load_account(db_session, account_json):
    account = db_session.get(AIProviderAccount, uuid.UUID(str(account_json["id"])))
    assert account is not None
    return account


def test_adapter_for_returns_reason_when_account_has_no_credential(client, db_session, org):
    headers = org["headers"]
    provider = mk_provider(client, headers)
    account_json = mk_account(client, headers, provider["id"], "NoCredential", with_credential=False)
    account = load_account(db_session, account_json)

    assert not account.credential_ciphertext

    adapter, reason = ai_center_service.adapter_for(db_session, account)

    assert adapter is None
    assert reason == "no credential stored for this account"


def test_adapter_for_returns_reason_when_credential_key_is_missing(client, db_session, org, monkeypatch):
    headers = org["headers"]
    provider = mk_provider(client, headers)
    account_json = mk_account(client, headers, provider["id"], "MissingKey")
    account = load_account(db_session, account_json)

    assert account.credential_ciphertext

    monkeypatch.setattr(settings, "AI_CREDENTIAL_KEY", None)

    adapter, reason = ai_center_service.adapter_for(db_session, account)

    assert adapter is None
    assert isinstance(reason, str)
    assert reason
    assert "key" in reason.lower()


def test_adapter_for_builds_anthropic_adapter_from_account_credential(client, db_session, org):
    headers = org["headers"]
    provider = mk_provider(client, headers)
    account_json = mk_account(client, headers, provider["id"], "BoundCredential")
    account = load_account(db_session, account_json)

    adapter, reason = ai_center_service.adapter_for(db_session, account)

    assert reason is None
    assert isinstance(adapter, AnthropicAdapter)


def test_adapter_for_returns_no_adapter_reason_before_checking_credentials(client, db_session, org):
    headers = org["headers"]
    provider = mk_provider(client, headers, name="Unimplemented Provider", adapter_key=None)
    account_json = mk_account(client, headers, provider["id"], "NoAdapter", with_credential=False)
    account = load_account(db_session, account_json)

    adapter, reason = ai_center_service.adapter_for(db_session, account)

    assert adapter is None
    assert reason == "no adapter implemented for provider 'Unimplemented Provider'"
