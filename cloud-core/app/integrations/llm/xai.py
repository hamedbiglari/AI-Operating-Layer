"""xAI Responses API adapter (ADR-121 boundary).

Uses the current Responses API, disables provider-side response storage, and
keeps prompts and response bodies out of errors and logs.
"""
from __future__ import annotations

import json

import httpx

from app.core.config import settings
from app.integrations.llm.base import (
    AdapterError,
    AdapterResult,
    ModelRequest,
    parse_retry_after,
    require_invocation_permit,
)
from app.models.enums import AIExecutionStatus


class XAIResponsesAdapter:
    provider = "xai"

    def __init__(self, *, transport: httpx.BaseTransport | None = None, api_key: str | None = None,
                 api_base_url: str = "https://api.x.ai/v1") -> None:
        self._transport = transport
        self._api_key = api_key
        self._api_base_url = api_base_url.rstrip("/")

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def invoke(self, request: ModelRequest, *, model: str, execution) -> AdapterResult:  # noqa: ANN001
        require_invocation_permit(execution)
        if not self._api_key:
            raise AdapterError(error_code="not_configured", status=AIExecutionStatus.FAILED,
                               retryable=False, safe_message="Provider credential is not configured")

        input_items = []
        if request.system:
            input_items.append({"role": "system", "content": request.system})
        input_items.append({"role": "user", "content": request.prompt})
        body = {
            "model": model,
            "input": input_items,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "content-type": "application/json"}
        cap = settings.AI_MAX_RESPONSE_BYTES
        try:
            with httpx.Client(timeout=settings.AI_PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                with client.stream("POST", f"{self._api_base_url}/responses", headers=headers, json=body) as response:
                    request_id = response.headers.get("x-request-id") or response.headers.get("request-id")
                    retry_after = parse_retry_after(response.headers.get("retry-after"))
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > cap:
                            raise AdapterError(error_code="response_too_large", status=AIExecutionStatus.FAILED,
                                               retryable=False, provider_request_id=request_id,
                                               safe_message=f"Provider response exceeded {cap} bytes")
                        chunks.append(chunk)
                    status_code = response.status_code
                    raw = b"".join(chunks)
        except AdapterError:
            raise
        except httpx.TimeoutException:
            raise AdapterError(error_code="timeout", status=AIExecutionStatus.TIMEOUT, retryable=True,
                               safe_message="Provider request timed out") from None
        except httpx.HTTPError as exc:
            raise AdapterError(error_code="network_error", status=AIExecutionStatus.FAILED, retryable=True,
                               safe_message=f"Network error contacting provider ({type(exc).__name__})") from None

        if status_code != 200:
            err = _http_error(status_code, request_id)
            err.retry_after_seconds = retry_after
            raise err

        try:
            data = json.loads(raw)
            response_status = data.get("status")
            if response_status not in ("completed", "incomplete"):
                raise TypeError("response status is missing or unsupported")
            output = data["output"]
            if not isinstance(output, list):
                raise TypeError("output is not a list")
            pieces = []
            refusal = False
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "assistant":
                    continue
                content = item.get("content")
                if isinstance(content, list):
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        if part.get("type") == "output_text":
                            pieces.append(part.get("text", ""))
                        elif part.get("type") == "refusal":
                            pieces.append(part.get("refusal", ""))
                            refusal = True
                elif isinstance(content, str):
                    pieces.append(content)
            text = "".join(pieces)
            if not text:
                raise TypeError("assistant text is missing")
            usage = data.get("usage") or {}
            if not isinstance(usage, dict):
                raise TypeError("usage is malformed")
            incomplete_details = data.get("incomplete_details") or {}
            if not isinstance(incomplete_details, dict):
                raise TypeError("incomplete details are malformed")
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise AdapterError(error_code="invalid_response", status=AIExecutionStatus.FAILED,
                               retryable=False, provider_request_id=request_id,
                               safe_message="Provider returned a malformed response") from None

        incomplete_reason = incomplete_details.get("reason")
        stop_reason = "SAFETY_BLOCKED" if refusal else ("COMPLETED" if response_status == "completed" else (
            "TOKEN_LIMIT" if incomplete_reason == "max_output_tokens" else "INCOMPLETE")
        )
        return AdapterResult(
            text=text,
            input_tokens=_int_or_none(usage.get("input_tokens")),
            output_tokens=_int_or_none(usage.get("output_tokens")),
            provider_request_id=request_id or _str_or_none(data.get("id")),
            model_version=_str_or_none(data.get("model")),
            stop_reason=stop_reason,
        )

    def test_connection(self) -> tuple[str, int | None, str]:
        """List models without invoking a model or consuming inference tokens."""
        if not self._api_key:
            return "BLOCKED_EXTERNAL_DEPENDENCY", None, "No credential configured"
        try:
            with httpx.Client(timeout=settings.AI_PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.get(f"{self._api_base_url}/models",
                                      headers={"Authorization": f"Bearer {self._api_key}"})
        except httpx.TimeoutException:
            return "FAIL", None, "Provider request timed out"
        except httpx.HTTPError as exc:
            return "FAIL", None, f"Network error ({type(exc).__name__})"
        if response.status_code == 200:
            try:
                count = len(response.json().get("data", []))
            except (ValueError, AttributeError):
                return "PARTIAL", 200, "Authenticated, but the model list was unreadable"
            return "PASS", 200, f"Authenticated; {count} models listed"
        return "FAIL", response.status_code, f"Provider answered HTTP {response.status_code}"


def _int_or_none(value) -> int | None:  # noqa: ANN001
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _str_or_none(value) -> str | None:  # noqa: ANN001
    return value[:200] if isinstance(value, str) and value else None


def _http_error(status_code: int, request_id: str | None) -> AdapterError:
    if status_code in (401, 403):
        return AdapterError(error_code="auth_failed", status=AIExecutionStatus.FAILED, retryable=False,
                            provider_request_id=request_id,
                            safe_message=f"Provider rejected the credential (HTTP {status_code})")
    if status_code == 402:
        return AdapterError(error_code="quota_exhausted", status=AIExecutionStatus.FAILED, retryable=False,
                            provider_request_id=request_id,
                            safe_message="Provider quota or credit exhausted (HTTP 402)")
    if status_code == 429:
        return AdapterError(error_code="rate_limited", status=AIExecutionStatus.RATE_LIMITED, retryable=True,
                            provider_request_id=request_id, safe_message="Provider rate limit (HTTP 429)")
    if status_code == 408:
        return AdapterError(error_code="timeout", status=AIExecutionStatus.TIMEOUT, retryable=True,
                            provider_request_id=request_id, safe_message="Provider timeout (HTTP 408)")
    if status_code >= 500:
        return AdapterError(error_code="provider_error", status=AIExecutionStatus.FAILED, retryable=True,
                            provider_request_id=request_id,
                            safe_message=f"Provider server error (HTTP {status_code})")
    return AdapterError(error_code="invalid_request", status=AIExecutionStatus.FAILED, retryable=False,
                        provider_request_id=request_id,
                        safe_message=f"Provider rejected the request (HTTP {status_code})")
