"""Dependency-contract regression tests for Anthropic connectivity checks."""

import httpx
import pytest

from app.core.config import settings
from app.integrations.llm.anthropic import AnthropicAdapter, ANTHROPIC_VERSION


API_KEY = "sk-test-anthropic-contract"


def adapter_for(handler, *, api_key=API_KEY):
    return AnthropicAdapter(transport=httpx.MockTransport(handler), api_key=api_key)


def test_connection_without_credential_is_blocked_without_request():
    def unexpected_request(request):
        pytest.fail(f"unexpected provider request: {request.method} {request.url}")

    verdict, status, message = adapter_for(unexpected_request, api_key=None).test_connection()

    assert verdict == "BLOCKED_EXTERNAL_DEPENDENCY"
    assert status is None
    assert message == "No credential configured"


def test_connection_lists_models_with_authenticated_get_and_normalized_base_url(monkeypatch):
    monkeypatch.setattr(settings, "ANTHROPIC_API_BASE_URL", "https://provider.invalid/custom///")
    monkeypatch.setattr(settings, "AI_PROVIDER_TIMEOUT_SECONDS", 4.5)
    observed = {}

    def handler(request):
        observed["method"] = request.method
        observed["url"] = str(request.url)
        observed["api_key"] = request.headers.get("x-api-key")
        observed["version"] = request.headers.get("anthropic-version")
        return httpx.Response(200, json={"data": [{"id": "claude-a"}, {"id": "claude-b"}]})

    verdict, status, message = adapter_for(handler).test_connection()

    assert (verdict, status, message) == ("PASS", 200, "Authenticated; 2 models listed")
    assert observed == {
        "method": "GET",
        "url": "https://provider.invalid/custom/v1/models",
        "api_key": API_KEY,
        "version": ANTHROPIC_VERSION,
    }


@pytest.mark.parametrize("body", [b"not-json", b"{\"data\":"])
def test_connection_reports_unreadable_success_body_as_partial(body):
    def handler(request):
        return httpx.Response(200, content=body)

    assert adapter_for(handler).test_connection() == (
        "PARTIAL", 200, "Authenticated, but the model list was unreadable"
    )


def test_connection_reports_empty_model_list_as_authenticated():
    def handler(request):
        return httpx.Response(200, json={"data": []})

    assert adapter_for(handler).test_connection() == (
        "PASS", 200, "Authenticated; 0 models listed"
    )


@pytest.mark.parametrize("status_code", [401, 403, 429, 500])
def test_connection_reports_provider_http_error_status(status_code):
    def handler(request):
        return httpx.Response(status_code, json={"error": "provider detail"})

    assert adapter_for(handler).test_connection() == (
        "FAIL", status_code, f"Provider answered HTTP {status_code}"
    )


def test_connection_reports_timeout_without_leaking_details():
    def handler(request):
        raise httpx.ReadTimeout("sensitive transport detail", request=request)

    assert adapter_for(handler).test_connection() == (
        "FAIL", None, "Provider request timed out"
    )


def test_connection_reports_other_http_errors_by_exception_type_only():
    def handler(request):
        raise httpx.ConnectError("private endpoint detail", request=request)

    verdict, status, message = adapter_for(handler).test_connection()

    assert verdict == "FAIL"
    assert status is None
    assert message == "Network error (ConnectError)"
    assert "private endpoint detail" not in message
