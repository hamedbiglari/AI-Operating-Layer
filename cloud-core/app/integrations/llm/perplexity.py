"""Perplexity Agent API adapter (ADR-121 boundary).

The legacy Sonar Chat Completions route has been superseded by the Agent API.
This adapter sends only the configured model call and does not add search tools.
Provider-reported usage and cost stay unknown when absent; request and response
bodies are never copied into errors or logs.
"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

import httpx

from app.core.config import settings
from app.integrations.llm.base import (
    AdapterError,
    AdapterResult,
    ModelRequest,
    parse_retry_after,
    register_adapter,
    require_invocation_permit,
)
from app.models.enums import AIExecutionStatus


class PerplexityAdapter:
    provider = "perplexity"

    def __init__(self, *, transport: httpx.BaseTransport | None = None, api_key: str | None = None,
                 api_base_url: str = "https://api.perplexity.ai/v1") -> None:
        self._transport = transport
        self._api_key_override = api_key
        self._api_base_url = api_base_url.rstrip("/")

    def _api_key(self) -> str | None:
        return self._api_key_override

    def is_configured(self) -> bool:
        return bool(self._api_key())

    def invoke(self, request: ModelRequest, *, model: str, execution) -> AdapterResult:  # noqa: ANN001
        require_invocation_permit(execution)
        key = self._api_key()
        if not key:
            raise AdapterError(error_code="not_configured", status=AIExecutionStatus.FAILED,
                               retryable=False, safe_message="Provider credential is not configured")

        body = {
            "model": model,
            "input": request.prompt,
            "max_output_tokens": request.max_output_tokens,
            "store": False,
        }
        if request.system:
            body["instructions"] = request.system
        headers = {"Authorization": f"Bearer {key}", "content-type": "application/json"}
        cap = settings.AI_MAX_RESPONSE_BYTES
        try:
            with httpx.Client(timeout=settings.AI_PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                with client.stream("POST", f"{self._api_base_url}/agent", headers=headers, json=body) as response:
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
            if not isinstance(data, dict):
                raise TypeError("response is not an object")
            response_status = data.get("status")
            if response_status in ("failed", "cancelled"):
                raise AdapterError(error_code="provider_error", status=AIExecutionStatus.FAILED,
                                   retryable=False, provider_request_id=request_id or _str_or_none(data.get("id")),
                                   safe_message="Provider could not complete the request")
            if response_status not in ("completed", "incomplete"):
                raise TypeError("response status is missing or unsupported")
            output = data["output"]
            if not isinstance(output, list):
                raise TypeError("output is not a list")
            pieces = []
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "assistant":
                    continue
                content = item.get("content")
                if isinstance(content, list):
                    pieces.extend(part.get("text", "") for part in content
                                  if isinstance(part, dict) and part.get("type") == "output_text")
                elif isinstance(content, str):
                    pieces.append(content)
            text = "".join(pieces)
            if not text:
                raise TypeError("assistant text is missing")
            usage = data.get("usage")
            if usage is None:
                usage = {}
            if not isinstance(usage, dict):
                raise TypeError("usage is malformed")
            cost = usage.get("cost")
            if cost is None:
                cost = {}
            if not isinstance(cost, dict):
                raise TypeError("cost is malformed")
            incomplete_details = data.get("incomplete_details")
            if incomplete_details is None:
                incomplete_details = {}
            if not isinstance(incomplete_details, dict):
                raise TypeError("incomplete details are malformed")
        except AdapterError:
            raise
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise AdapterError(error_code="invalid_response", status=AIExecutionStatus.FAILED,
                               retryable=False, provider_request_id=request_id,
                               safe_message="Provider returned a malformed response") from None

        incomplete_reason = incomplete_details.get("reason")
        stop_reason = "COMPLETED" if response_status == "completed" else (
            "TOKEN_LIMIT" if incomplete_reason == "max_output_tokens" else "INCOMPLETE")
        return AdapterResult(
            text=text,
            input_tokens=_int_or_none(usage.get("input_tokens")),
            output_tokens=_int_or_none(usage.get("output_tokens")),
            provider_request_id=request_id or _str_or_none(data.get("id")),
            model_version=_str_or_none(data.get("model")),
            actual_cost=_decimal_or_none(cost.get("total_cost")),
            currency=_str_or_none(cost.get("currency")),
            stop_reason=stop_reason,
        )

    def test_connection(self) -> tuple[str, int | None, str]:
        """The public model-list endpoint proves reachability, not credential validity."""
        key = self._api_key()
        if not key:
            return "BLOCKED_EXTERNAL_DEPENDENCY", None, "No credential configured"
        try:
            with httpx.Client(timeout=settings.AI_PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.get(f"{self._api_base_url}/models",
                                      headers={"Authorization": f"Bearer {key}"})
        except httpx.TimeoutException:
            return "FAIL", None, "Provider request timed out"
        except httpx.HTTPError as exc:
            return "FAIL", None, f"Network error ({type(exc).__name__})"
        if response.status_code == 200:
            try:
                count = len(response.json().get("data", []))
            except (ValueError, AttributeError):
                return "PARTIAL", 200, "Model endpoint reachable; response could not be read"
            return "PARTIAL", 200, f"Model endpoint reachable; credential not verified ({count} models listed)"
        return "FAIL", response.status_code, f"Provider answered HTTP {response.status_code}"


def _int_or_none(value) -> int | None:  # noqa: ANN001
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _str_or_none(value) -> str | None:  # noqa: ANN001
    return value[:200] if isinstance(value, str) and value else None


def _decimal_or_none(value) -> Decimal | None:  # noqa: ANN001
    if isinstance(value, bool) or value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and amount >= 0 else None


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


register_adapter(PerplexityAdapter())
