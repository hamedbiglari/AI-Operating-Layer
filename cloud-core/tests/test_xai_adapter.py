"""Contract tests for the xAI Responses adapter; all provider calls are mocked."""

import json

import httpx
import pytest

from app.integrations.llm.base import AdapterError, InvocationPermitError, ModelRequest
from app.integrations.llm.xai import XAIResponsesAdapter
from app.models.enums import AIExecutionStatus

KEY = "xai-test-not-a-real-key"
PROMPT = "a prompt that must never appear in an error"


class Running:
    """Stand-in for a persisted execution; the permit check is tested separately."""


@pytest.fixture
def permitted(monkeypatch):
    monkeypatch.setattr("app.integrations.llm.xai.require_invocation_permit", lambda execution: None)
    return Running()


def request():
    return ModelRequest(prompt=PROMPT, system="trusted system policy", max_output_tokens=73)


def answer(*, status="completed", text="finding", usage=None, details=None):
    return {
        "id": "resp_42",
        "model": "grok-test",
        "status": status,
        "output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": text},
        ]}],
        "usage": usage if usage is not None else {"input_tokens": 12, "output_tokens": 5},
        "incomplete_details": details,
    }


def adapter(handler, *, key=KEY):
    return XAIResponsesAdapter(transport=httpx.MockTransport(handler), api_key=key)


def responds(status=200, body=None, headers=None):
    def handler(_request):
        return httpx.Response(status, json=body if body is not None else answer(), headers=headers or {})

    return handler


def test_it_sends_the_responses_request_with_system_and_user_separate(permitted):
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=answer())

    adapter(handler).invoke(request(), model="grok-test", execution=permitted)

    assert seen["url"] == "https://api.x.ai/v1/responses"
    assert seen["auth"] == f"Bearer {KEY}"
    assert seen["body"] == {
        "model": "grok-test",
        "input": [
            {"role": "system", "content": "trusted system policy"},
            {"role": "user", "content": PROMPT},
        ],
        "max_output_tokens": 73,
        "store": False,
    }


def test_it_reads_text_usage_and_provider_request_id(permitted):
    result = adapter(responds(headers={"x-request-id": "req_42"})).invoke(
        request(), model="grok-test", execution=permitted
    )

    assert result.text == "finding"
    assert (result.input_tokens, result.output_tokens) == (12, 5)
    assert result.provider_request_id == "req_42"
    assert result.model_version == "grok-test"
    assert result.stop_reason == "COMPLETED"
    assert result.actual_cost is None


def test_incomplete_responses_and_refusals_are_normalised(permitted):
    truncated = adapter(responds(body=answer(status="incomplete", details={"reason": "max_output_tokens"})))
    refused_body = answer()
    refused_body["output"][0]["content"] = [{"type": "refusal", "refusal": "cannot help"}]

    assert truncated.invoke(request(), model="grok-test", execution=permitted).stop_reason == "TOKEN_LIMIT"
    assert adapter(responds(body=refused_body)).invoke(
        request(), model="grok-test", execution=permitted
    ).stop_reason == "SAFETY_BLOCKED"


def test_missing_usage_is_not_estimated(permitted):
    body = answer()
    body.pop("usage")
    result = adapter(responds(body=body)).invoke(request(), model="grok-test", execution=permitted)

    assert result.input_tokens is None and result.output_tokens is None


def test_malformed_response_is_a_safe_non_retryable_failure(permitted):
    with pytest.raises(AdapterError) as raised:
        adapter(responds(body={"status": "completed", "output": []})).invoke(
            request(), model="grok-test", execution=permitted
        )

    assert raised.value.error_code == "invalid_response"
    assert raised.value.retryable is False
    assert PROMPT not in raised.value.safe_message and KEY not in raised.value.safe_message


@pytest.mark.parametrize("status,code,retryable,exec_status", [
    (401, "auth_failed", False, AIExecutionStatus.FAILED),
    (403, "auth_failed", False, AIExecutionStatus.FAILED),
    (402, "quota_exhausted", False, AIExecutionStatus.FAILED),
    (429, "rate_limited", True, AIExecutionStatus.RATE_LIMITED),
    (408, "timeout", True, AIExecutionStatus.TIMEOUT),
    (500, "provider_error", True, AIExecutionStatus.FAILED),
    (503, "provider_error", True, AIExecutionStatus.FAILED),
    (400, "invalid_request", False, AIExecutionStatus.FAILED),
])
def test_http_errors_map_to_the_shared_vocabulary(permitted, status, code, retryable, exec_status):
    with pytest.raises(AdapterError) as raised:
        adapter(responds(status=status, body={"error": {"message": PROMPT, "key": KEY}})).invoke(
            request(), model="grok-test", execution=permitted
        )

    assert raised.value.error_code == code
    assert raised.value.retryable is retryable
    assert raised.value.status == exec_status
    assert PROMPT not in raised.value.safe_message and KEY not in raised.value.safe_message


def test_rate_limit_preserves_bounded_retry_after(permitted):
    with pytest.raises(AdapterError) as raised:
        adapter(responds(status=429, headers={"retry-after": "17"})).invoke(
            request(), model="grok-test", execution=permitted
        )

    assert raised.value.retry_after_seconds == 17


def test_network_failures_are_retryable(permitted):
    def timeout(_request):
        raise httpx.TimeoutException("slow")

    def disconnected(_request):
        raise httpx.ConnectError("refused")

    for handler, code, status in (
        (timeout, "timeout", AIExecutionStatus.TIMEOUT),
        (disconnected, "network_error", AIExecutionStatus.FAILED),
    ):
        with pytest.raises(AdapterError) as raised:
            adapter(handler).invoke(request(), model="grok-test", execution=permitted)
        assert raised.value.error_code == code
        assert raised.value.retryable is True
        assert raised.value.status == status


def test_provider_response_size_is_bounded(permitted, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "AI_MAX_RESPONSE_BYTES", 50)
    with pytest.raises(AdapterError) as raised:
        adapter(responds(body=answer(text="x" * 5000))).invoke(
            request(), model="grok-test", execution=permitted
        )

    assert raised.value.error_code == "response_too_large"
    assert raised.value.retryable is False


def test_provider_call_requires_an_invocation_permit():
    with pytest.raises(InvocationPermitError):
        adapter(responds()).invoke(request(), model="grok-test", execution=None)


def test_connection_check_lists_models_without_inference():
    seen = {}

    def handler(req):
        seen["method"] = req.method
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"data": [{"id": "grok-a"}, {"id": "grok-b"}]})

    verdict, status, message = adapter(handler).test_connection()

    assert (verdict, status) == ("PASS", 200)
    assert "2 models" in message
    assert seen == {"method": "GET", "url": "https://api.x.ai/v1/models"}


def test_connection_check_handles_missing_key_and_malformed_model_list():
    assert XAIResponsesAdapter().test_connection() == (
        "BLOCKED_EXTERNAL_DEPENDENCY", None, "No credential configured"
    )
    assert adapter(responds(body=[])).test_connection() == (
        "PARTIAL", 200, "Authenticated, but the model list was unreadable"
    )


@pytest.mark.parametrize("alias", ["xai", "x_ai", "xai_grok", "x_ai_grok", "grok"])
def test_ai_center_resolves_supported_xai_provider_aliases(alias):
    from app.services.ai_center_service import adapter_class

    assert adapter_class(alias) is XAIResponsesAdapter


def test_ai_center_binds_xai_to_the_decrypted_account_key(monkeypatch):
    from types import SimpleNamespace

    from app.services import ai_center_service

    provider = SimpleNamespace(adapter_key="grok", api_base_url="https://api.x.ai/v1", name="xAI")
    account = SimpleNamespace(provider_id="provider-1", credential_ciphertext="encrypted")

    class ProviderLookup:
        def get(self, model, provider_id):
            assert provider_id == "provider-1"
            return provider

    monkeypatch.setattr(ai_center_service.credential_crypto, "decrypt", lambda value: KEY)
    bound, reason = ai_center_service.adapter_for(ProviderLookup(), account)

    assert reason is None
    assert isinstance(bound, XAIResponsesAdapter)
    assert bound._api_key == KEY
    assert bound._api_base_url == "https://api.x.ai/v1"
    assert bound.is_configured()


def test_ai_center_rejects_unapproved_xai_api_base_urls(monkeypatch):
    from types import SimpleNamespace

    from app.services import ai_center_service

    provider = SimpleNamespace(adapter_key="xai", api_base_url="https://attacker.invalid/v1", name="xAI")
    account = SimpleNamespace(provider_id="provider-1", credential_ciphertext="encrypted")

    class ProviderLookup:
        def get(self, model, provider_id):
            return provider

    monkeypatch.setattr(ai_center_service.credential_crypto, "decrypt", lambda value: KEY)
    bound, reason = ai_center_service.adapter_for(ProviderLookup(), account)

    assert bound is None
    assert reason == "configured provider URL is not an approved HTTPS endpoint"
