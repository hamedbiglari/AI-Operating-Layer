"""Google Antigravity synchronous, text-only Interactions adapter."""
from __future__ import annotations

import json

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


from app.integrations.llm.openai import _http_error, _int_or_none


class AntigravityAdapter:
    provider = "antigravity"

    def __init__(self, *, api_key=None, transport=None):
        self.key = api_key
        self._transport = transport

    def is_configured(self):
        return bool(self.key)

    def test_connection(self):
        if not self.key:
            return "BLOCKED_EXTERNAL_DEPENDENCY", None, "Missing Gemini API key"
        return "PARTIAL", None, "Credential present; agent access requires an interaction"

    def invoke(self, request: ModelRequest, *, model: str, execution) -> AdapterResult:
        require_invocation_permit(execution)
        if not self.key:
            raise _http_error(401, None)
        url = "https://generativelanguage.googleapis.com/v1beta/interactions"
        headers = {"x-goog-api-key": self.key}
        body = {"agent": model, "input": request.prompt, "environment": "remote",
                "tools": [], "generation_config": {"max_output_tokens": request.max_output_tokens}}
        if request.system:
            body["system_instruction"] = request.system
        cap = settings.AI_MAX_RESPONSE_BYTES
        try:
            with httpx.Client(timeout=settings.AI_PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                with client.stream("POST", url, headers=headers, json=body) as response:
                    request_id = response.headers.get("x-request-id")
                    retry_after = parse_retry_after(response.headers.get("retry-after"))
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > cap:
                            raise AdapterError(
                                error_code="response_too_large", status=AIExecutionStatus.FAILED,
                                retryable=False, provider_request_id=request_id,
                                safe_message=f"Provider response exceeded {cap} bytes",
                            )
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
            messages = [step for step in data.get("steps", []) if step.get("type") == "model_output"
                        or (step.get("type") == "model_content")]
            parts = messages[-1].get("content", []) if messages else data.get("outputs", [])
            answer = data.get("output_text") or "".join(p["text"] for p in parts if p.get("type") == "text")
            if data.get("status") != "completed" or not answer:
                raise ValueError()
            usage = data.get("usage") or {}
            return AdapterResult(text=answer, provider_request_id=data.get("id"), model_version=model,
                                 input_tokens=_int_or_none(usage.get("total_input_tokens")),
                                 output_tokens=_int_or_none(usage.get("total_output_tokens")), stop_reason="COMPLETED")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise AdapterError(error_code="invalid_response", status=AIExecutionStatus.FAILED,
                               retryable=False, safe_message="No completed text interaction") from None
