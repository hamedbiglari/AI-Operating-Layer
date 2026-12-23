"""Contract tests for the Perplexity Agent API adapter; provider calls are mocked."""

import json
from decimal import Decimal

import httpx
import pytest

from app.integrations.llm.base import AdapterError, InvocationPermitError, ModelRequest
from app.integrations.llm.perplexity import PerplexityAdapter
from app.models.enums import AIExecutionStatus

KEY = "pplx-test-not-a-real-key"
PROMPT = "a prompt that must never appear in an error"


class Running:
    """Stand-in for a persisted execution; the permit check is tested separately."""


@pytest.fixture
def permitted(monkeypatch):
    monkeypatch.setattr("app.integrations.llm.perplexity.require_invocation_permit", lambda execution: None)
    return Running()


def request():
    return ModelRequest(prompt=PROMPT, system="trusted system policy", max_output_tokens=73)


def answer(*, status="completed", text="finding", usage=None, details=None):
    return {
        "id": "resp_42",
        "model": "perplexity/sonar",
        "status": status,
        "output": [{"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": text},
        ]}],
        "usage": usage if usage is not None else {
            "input_tokens": 12,
            "output_tokens": 5,
            "cost": {"total_cost": "0.012", "currency": "USD"},
        },
        "incomplete_details": details,
    }


def adapter(handler, *, key=KEY):
    return PerplexityAdapter(transport=httpx.MockTransport(handler), api_key=key)


def responds(status=200, body=None, headers=None):
    def handler(_request):
        return httpx.Response(status, json=body if body is not None else answer(), headers=headers or {})

    return handler


def test_it_sends_the_agent_api_request_with_storage_disabled(permitted):
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=answer())

    adapter(handler).invoke(request(), model="perplexity/sonar", execution=permitted)

    assert seen["url"] == "https://api.perplexity.ai/v1/agent"
    assert seen["auth"] == f"Bearer {KEY}"
    assert seen["body"] == {
        "model": "perplexity/sonar",
        "input": PROMPT,
        "max_output_tokens": 73,
        "store": False,
        "instructions": "trusted system policy",
    }


def test_it_reads_output_usage_cost_and_request_id(permitted):
    result = adapter(responds(headers={"x-request-id": "req_42"})).invoke(
        request(), model="perplexity/sonar", execution=permitted
    )

    assert result.text == "finding"
    assert (result.input_tokens, result.output_tokens) == (12, 5)
    assert result.provider_request_id == "req_42"
    assert result.model_version == "perplexity/sonar"
    assert (result.actual_cost, result.currency) == (Decimal("0.012"), "USD")
    assert result.stop_reason == "COMPLETED"


def test_incomplete_responses_are_normalised(permitted):
    token_limited = answer(status="incomplete", details={"reason": "max_output_tokens"})
    other_incomplete = answer(status="incomplete", details={"reason": "content_filter"})

    assert adapter(responds(body=token_limited)).invoke(
        request(), model="perplexity/sonar", execution=permitted
    ).stop_reason == "TOKEN_LIMIT"
    assert adapter(responds(body=other_incomplete)).invoke(
        request(), model="perplexity/sonar", execution=permitted
    ).stop_reason == "INCOMPLETE"


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_200_wrapped_terminal_failures_do_not_become_success(permitted, status):
    body = answer(status=status)
    body["output"] = []
    body["error"] = {"message": PROMPT}

    with pytest.raises(AdapterError) as raised:
        adapter(responds(body=body)).invoke(request(), model="perplexity/sonar", execution=permitted)

    assert raised.value.error_code == "provider_error"
    assert raised.value.status == AIExecutionStatus.FAILED
    assert raised.value.retryable is False
    assert PROMPT not in raised.value.safe_message and KEY not in raised.value.safe_message


@pytest.mark.parametrize("body", [
    [],
    {"output": [{"type": "message", "role": "assistant", "content": "finding"}]},
    {**answer(), "usage": {"input_tokens": 1, "output_tokens": 2, "cost": []}},
    {**answer(), "incomplete_details": []},
])
def test_malformed_response_shapes_are_reported_as_adapter_errors(permitted, body):
    with pytest.raises(AdapterError) as raised:
        adapter(responds(body=body)).invoke(request(), model="perplexity/sonar", execution=permitted)

    assert raised.value.error_code == "invalid_response"
    assert raised.value.retryable is False


def test_missing_or_unsupported_status_is_not_reported_as_success(permitted):
    body = answer()
    body.pop("status")

    with pytest.raises(AdapterError) as raised:
        adapter(responds(body=body)).invoke(request(), model="perplexity/sonar", execution=permitted)

    assert raised.value.error_code == "invalid_response"
    assert raised.value.retryable is False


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
            request(), model="perplexity/sonar", execution=permitted
        )

    assert raised.value.error_code == code
    assert raised.value.retryable is retryable
    assert raised.value.status == exec_status
    assert PROMPT not in raised.value.safe_message and KEY not in raised.value.safe_message


def test_rate_limit_preserves_retry_after(permitted):
    with pytest.raises(AdapterError) as raised:
        adapter(responds(status=429, headers={"retry-after": "17"})).invoke(
            request(), model="perplexity/sonar", execution=permitted
        )

    assert raised.value.retry_after_seconds == 17


def test_provider_call_requires_an_invocation_permit():
    with pytest.raises(InvocationPermitError):
        adapter(responds()).invoke(request(), model="perplexity/sonar", execution=None)


def test_connection_check_reports_reachability_without_claiming_authentication():
    seen = {}

    def handler(req):
        seen["method"] = req.method
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"data": [{"id": "sonar"}]})

    assert adapter(handler).test_connection() == (
        "PARTIAL", 200, "Model endpoint reachable; credential not verified (1 models listed)"
    )
    assert seen == {"method": "GET", "url": "https://api.perplexity.ai/v1/models"}


def test_connection_check_handles_missing_key_and_malformed_model_list():
    assert PerplexityAdapter().test_connection() == (
        "BLOCKED_EXTERNAL_DEPENDENCY", None, "No credential configured"
    )
    assert adapter(responds(body=[])).test_connection() == (
        "PARTIAL", 200, "Model endpoint reachable; response could not be read"
    )
