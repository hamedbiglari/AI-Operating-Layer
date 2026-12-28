"""Provider-agnostic AI gateway: OpenAI-compatible adapters incl. GapGPT-like gateways (section 12).

One OpenAI-compatible adapter, parameterised by the provider's configured api_base_url, serves
direct OpenAI and authorised intermediary gateways. Adapters are only reported as implemented when
one really exists; credentials never appear in API responses.
"""
from __future__ import annotations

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
    assert ai_center_service.IMPLEMENTED_ADAPTERS["gapgpt"] is OpenAIAdapter
    assert ai_center_service.IMPLEMENTED_ADAPTERS["anthropic"] is AnthropicAdapter
    # A provider with no implemented adapter stays honest: routing skips it, never fakes a call.
    assert ai_center_service.adapter_class("google") is None
    assert ai_center_service.adapter_class("azure") is None


def test_adapter_for_binds_the_providers_configured_endpoint(client, db_session, funded_register_org):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "GapGPT", "gapgpt", "https://gapgpt.example/v1")
    account = _account(client, org["headers"], provider["id"])
    adapter, why = ai_center_service.adapter_for(db_session, _account_row(db_session, account["id"]))
    assert adapter is not None and why is None
    assert adapter._url("/chat/completions") == "https://gapgpt.example/v1/chat/completions"
    assert adapter._url("/models") == "https://gapgpt.example/v1/models"


def test_base_url_without_v1_is_not_doubled():
    assert OpenAIAdapter(api_key=KEY)._url("/chat/completions") == "https://api.openai.com/v1/chat/completions"
    assert OpenAIAdapter(api_key=KEY, api_base_url="https://x.example/v1/")._url("/models") == "https://x.example/v1/models"


def test_openai_compatible_adapter_calls_the_configured_endpoint(monkeypatch):
    monkeypatch.setattr("app.integrations.llm.openai.require_invocation_permit", lambda execution: None)
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"id": "x", "model": "gpt-x",
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    adapter = OpenAIAdapter(transport=httpx.MockTransport(handler), api_key=KEY,
                            api_base_url="https://gapgpt.example/v1")
    result = adapter.invoke(ModelRequest(prompt="hi", max_output_tokens=8), model="gpt-x", execution=object())
    assert result.text == "ok"
    assert seen["url"] == "https://gapgpt.example/v1/chat/completions"
    assert seen["auth"] == f"Bearer {KEY}"


def test_connection_test_uses_the_providers_configured_endpoint(client, funded_register_org, monkeypatch):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "GapGPT", "gapgpt", "https://gapgpt.example/v1")
    account = _account(client, org["headers"], provider["id"])
    captured = {}

    def factory(api_key, api_base_url=None):
        captured["api_base_url"] = api_base_url

        def handler(request):
            assert str(request.url) == "https://gapgpt.example/v1/models"
            return httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}, {"id": "c"}]})
        return OpenAIAdapter(transport=httpx.MockTransport(handler), api_key=api_key, api_base_url=api_base_url)

    monkeypatch.setitem(ai_center_service.IMPLEMENTED_ADAPTERS, "gapgpt", factory)
    result = client.post(f"{B}/accounts/{account['id']}/test", headers=org["headers"]).json()
    assert result["result"] == "PASS" and "3 models" in result["message"]
    assert captured["api_base_url"] == "https://gapgpt.example/v1"


def test_provider_api_reports_whether_an_adapter_is_implemented(client, funded_register_org):
    org = funded_register_org()
    openai = _provider(client, org["headers"], "OpenAI", "openai", "https://api.openai.com")
    gapgpt = _provider(client, org["headers"], "GapGPT", "gapgpt", "https://gapgpt.example/v1")
    google = _provider(client, org["headers"], "Google", "google")
    assert openai["adapter_implemented"] is True
    assert gapgpt["adapter_implemented"] is True
    assert google["adapter_implemented"] is False


def test_credentials_never_leak_through_provider_or_account_responses(client, funded_register_org):
    org = funded_register_org()
    provider = _provider(client, org["headers"], "GapGPT", "gapgpt", "https://gapgpt.example/v1")
    account = _account(client, org["headers"], provider["id"])
    blob = client.get(f"{B}/accounts/{account['id']}", headers=org["headers"]).text
    assert KEY not in blob and "credential_ciphertext" not in blob
    provider_blob = client.get(f"{B}/providers/{provider['id']}", headers=org["headers"]).text
    assert KEY not in provider_blob and "credential_ciphertext" not in provider_blob
