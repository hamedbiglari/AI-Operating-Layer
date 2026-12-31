"""AI gateway adapter registration and approved endpoint routing.

The shared OpenAI-compatible adapter serves providers with approved API endpoints. Adapters are only reported as implemented when
one really exists; credentials never appear in API responses.
"""
from __future__ import annotations

import json

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import settings
from app.integrations.llm.anthropic import AnthropicAdapter
from app.integrations.llm.base import ModelRequest
from app.integrations.llm.openai import OpenAIAdapter
from app.models.ai_center import AIProviderAccount
from app.models.user import User
from app.services import ai_center_service

B = "/api/v1/ai-center"
KEY = "sk-test-NOT-REAL-gateway-0001"


@pytest.fixture(autouse=True)
def cred_key(monkeypatch):
    monkeypatch.setattr(settings, "AI_CREDENTIAL_KEY", SecretStr(Fernet.generate_key().decode()))


def _provider(client, headers, name, adapter_key, api_base_url=None):
    body = {"name": name, "adapter_key": adapter_key}
    if api_base_url:
        body["api_base_url"] = api_base_url
    r = client.post(f"{B}/providers", headers=headers, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _account(client, headers, provider_id, label="A"):
    r = client.post(f"{B}/accounts", headers=headers, json={"provider_id": provider_id, "label": label})
    assert r.status_code == 201, r.text
    account = r.json()
    ok = client.put(f"{B}/accounts/{account['id']}/credential", headers=headers, json={"secret": KEY})
    assert ok.status_code == 200, ok.text
    return account


def _account_row(db_session, account_id):
    return db_session.execute(
        select(AIProviderAccount).where(AIProviderAccount.id == account_id)).scalar_one()


def test_openai_compatible_and_anthropic_adapters_are_implemented():
    assert ai_center_service.IMPLEMENTED_ADAPTERS["openai"] is OpenAIAdapter
    assert ai_center_service.adapter_class("gapgpt") is OpenAIAdapter
    assert ai_center_service.IMPLEMENTED_ADAPTERS["anthropic"] is AnthropicAdapter
    # A provider with no implemented adapter stays honest: routing skips it, never fakes a call.
    assert ai_center_service.adapter_class("google") is OpenAIAdapter
    assert ai_center_service.adapter_class("azure") is None


def test_adapter_for_binds_the_providers_configured_endpoint(client, db_session, funded_register_org):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "Mistral", "mistral", "https://api.mistral.ai/openai/v1")
    account = _account(client, org["headers"], provider["id"])
    adapter, why = ai_center_service.adapter_for(db_session, _account_row(db_session, account["id"]))
    assert adapter is not None and why is None
    assert adapter._endpoint_url("chat/completions") == "https://api.mistral.ai/openai/v1/chat/completions"
    assert adapter._endpoint_url("models") == "https://api.mistral.ai/openai/v1/models"


def test_base_url_without_v1_is_not_doubled():
    assert OpenAIAdapter(api_key=KEY)._endpoint_url("chat/completions") == "https://api.openai.com/v1/chat/completions"
    assert OpenAIAdapter(api_key=KEY, api_base_url="https://api.mistral.ai", api_prefix="/openai/v1")._endpoint_url("models") == "https://api.mistral.ai/openai/v1/models"


@pytest.mark.parametrize(("origin", "prefix"), [
    ("https://api.mistral.ai", "/openai/v1"),
    ("https://api.gapgpt.app", "/v1"),
])
def test_openai_compatible_adapter_calls_the_configured_endpoint(monkeypatch, origin, prefix):
    monkeypatch.setattr("app.integrations.llm.openai.require_invocation_permit", lambda execution: None)
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["payload"] = json.loads(request.read())
        return httpx.Response(200, json={"id": "x", "model": "gpt-x",
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    adapter = OpenAIAdapter(transport=httpx.MockTransport(handler), api_key=KEY,
                            api_base_url=origin, api_prefix=prefix, max_tokens_field="max_tokens")
    result = adapter.invoke(ModelRequest(prompt="hi", max_output_tokens=8), model="gpt-x", execution=object())
    assert result.text == "ok"
    assert seen["url"] == f"{origin}{prefix}/chat/completions"
    assert seen["auth"] == f"Bearer {KEY}"
    assert seen["payload"]["max_tokens"] == 8


def test_connection_test_uses_the_providers_configured_endpoint(client, funded_register_org, monkeypatch):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "Mistral", "mistral", "https://api.mistral.ai/openai/v1")
    account = _account(client, org["headers"], provider["id"])
    original_test_connection = OpenAIAdapter.test_connection

    def handler(request):
        assert str(request.url) == "https://api.mistral.ai/openai/v1/models"
        assert request.headers["authorization"] == f"Bearer {KEY}"
        return httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}, {"id": "c"}]})

    def test_connection(adapter):
        adapter._transport = httpx.MockTransport(handler)
        return original_test_connection(adapter)

    monkeypatch.setattr(OpenAIAdapter, "test_connection", test_connection)
    response = client.post(f"{B}/accounts/{account['id']}/test", headers=org["headers"])
    assert response.status_code == 200
    result = response.json()
    assert result["result"] == "PASS" and "3 models" in result["message"]


def test_provider_api_reports_whether_an_adapter_is_implemented(client, funded_register_org):
    org = funded_register_org()
    openai = _provider(client, org["headers"], "OpenAI", "openai", "https://api.openai.com")
    gapgpt = _provider(client, org["headers"], "GapGPT", "gapgpt", "https://api.gapgpt.app/v1")
    unknown = _provider(client, org["headers"], "Unknown", "unknown")
    google = _provider(client, org["headers"], "Google", "google")
    assert openai["adapter_implemented"] is True
    assert gapgpt["adapter_implemented"] is True
    assert unknown["adapter_implemented"] is False
    assert google["adapter_implemented"] is True


def test_credentials_never_leak_through_provider_or_account_responses(client, funded_register_org):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "GapGPT", "gapgpt", "https://gapgpt.example/v1")
    account = _account(client, org["headers"], provider["id"])
    blob = client.get(f"{B}/accounts/{account['id']}", headers=org["headers"]).text
    assert KEY not in blob and "credential_ciphertext" not in blob
    provider_blob = client.get(f"{B}/providers/{provider['id']}", headers=org["headers"]).text
    assert KEY not in provider_blob and "credential_ciphertext" not in provider_blob


@pytest.mark.parametrize(("url", "allowed"), [
    ("https://api.gapgpt.app/v1/", True),
    ("https://api.gapgpt.app/v1/other", False),
    ("https://gapgpt.example/v1", False),
    ("https://127.0.0.1/v1", False),
])
def test_gapgpt_account_only_uses_the_canonical_endpoint(client, db_session, funded_register_org, url, allowed):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "GapGPT", "gapgpt", url)
    account = _account(client, org["headers"], provider["id"])
    adapter, why = ai_center_service.adapter_for(db_session, _account_row(db_session, account["id"]))
    if allowed:
        assert why is None
        assert adapter._endpoint_url("models") == "https://api.gapgpt.app/v1/models"
    else:
        assert adapter is None and "approved HTTPS endpoint" in why


def test_gapgpt_rejects_http_provider_configuration(client, funded_register_org):
    org = funded_register_org()
    response = client.post(f"{B}/providers", headers=org["headers"], json={
        "name": "GapGPT", "adapter_key": "gapgpt", "api_base_url": "http://api.gapgpt.app/v1",
    })
    assert response.status_code == 422


def test_read_only_catalog_check_preserves_health_and_requires_tenant(client, funded_register_org, db_session, monkeypatch):
    h = funded_register_org()["headers"]
    provider = _provider(client, h, "Anthropic", "anthropic")
    account = _account(client, h, provider["id"])
    url = f"{B}/accounts/{account['id']}/test?selected_models=wanted"
    calls = []

    def handle(request):
        assert request.method == "GET" and request.url.path.endswith("/models")
        calls.append(request.url.params.get("after_id"))
        if len(calls) == 1:
            return httpx.Response(200, json={"data": [{"id": "x"}], "has_more": True, "last_id": "x"})
        return httpx.Response(200, json={"data": [{"id": "wanted"}], "has_more": False})

    stub = AnthropicAdapter(transport=httpx.MockTransport(handle), api_key=KEY)
    monkeypatch.setattr(ai_center_service, "adapter_for", lambda db, account: (stub, None))
    assert client.post(url, headers=funded_register_org()["headers"]).status_code == 404
    row = _account_row(db_session, account["id"])
    before = row.health_status, row.credential_last_tested_at
    result = client.post(url, headers=h)
    assert result.status_code == 200 and result.json()["model_compatibility"] == "verified"
    assert calls == [None, "x"] and KEY not in result.text
    db_session.refresh(row)
    assert (row.health_status, row.credential_last_tested_at) == before
