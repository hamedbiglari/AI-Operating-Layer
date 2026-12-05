"""
OpenAI adapter (ADR-121) — the second provider behind the same boundary as Anthropic.

Mirrors app/integrations/llm/anthropic.py exactly in behaviour: the non-bypass rule, the response-size cap,
honest token reporting, and a `safe_message` that never carries the prompt, the response body or a credential.
What differs is only what the provider's own API differs in:

  * endpoint            /v1/chat/completions   (DeepSeek uses its documented /chat/completions path)
  * authentication      Authorization: Bearer  (vs x-api-key + a version header)
  * output limit        max_completion_tokens  (the current field; max_tokens is the older name)
  * the answer          choices[0].message.content   (vs a list of content blocks)
  * token counts        usage.prompt_tokens / usage.completion_tokens
  * finish reason       "length" | "content_filter" | "stop"
  * request id          the `x-request-id` response header

No cost is ever reported: the chat endpoint does not say what it billed, so `actual_cost` stays None and the
wallet's own estimate stands rather than an invented figure.
"""
from __future__ import annotations

import json

import httpx

from app.core.config import settings
from app.integrations.llm.catalog import check_selected_models, fetch_cursor_model_catalog
from app.integrations.llm.base import (
    AdapterError,
    AdapterResult,
    ModelRequest,
    parse_retry_after,
    register_adapter,
    require_invocation_permit,
)
from app.models.enums import AIExecutionStatus


class OpenAIAdapter:
    provider = "openai"
    token_limit_field = "max_completion_tokens"
    api_origin: str | None = None
    model_catalog_path = "/v1/models"
    catalog_cursor_param = "after"
    chat_completions_path = "/v1/chat/completions"

    def __init__(self, *, transport: httpx.BaseTransport | None = None, api_key: str | None = None) -> None:
        self._transport = transport
        self._api_key_override = api_key

    def _api_key(self) -> str | None:
        if self._api_key_override is not None:
            return self._api_key_override
        secret = settings.OPENAI_API_KEY
        return secret.get_secret_value() if secret is not None else None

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
            self.token_limit_field: request.max_output_tokens,
            "messages": [{"role": "user", "content": request.prompt}],
        }
        if request.system:
            # separate channel: outranks anything in the user turn
            body["messages"].insert(0, {"role": "system", "content": request.system})
        headers = {"Authorization": f"Bearer {key}", "content-type": "application/json"}
        url = (self.api_origin or settings.OPENAI_API_BASE_URL).rstrip("/") + self.chat_completions_path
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
            choice = data["choices"][0]
            content = choice["message"]["content"]
            # content may be a plain string or a list of typed parts, depending on the model
            if isinstance(content, list):
                text = "".join(part.get("text", "") for part in content
                               if isinstance(part, dict) and part.get("type") in ("text", "output_text"))
            else:
                text = content or ""
            usage = data.get("usage") or {}
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise AdapterError(error_code="invalid_response", status=AIExecutionStatus.FAILED,
                               retryable=False, provider_request_id=request_id,
                               safe_message="Provider returned a malformed response") from None

        return AdapterResult(
            text=text,
            input_tokens=_int_or_none(usage.get("prompt_tokens")),
            output_tokens=_int_or_none(usage.get("completion_tokens")),
            provider_request_id=request_id or _str_or_none(data.get("id")),
            model_version=_str_or_none(data.get("model")),
            stop_reason={"length": "TOKEN_LIMIT", "content_filter": "SAFETY_BLOCKED"}.get(
                choice.get("finish_reason"), "COMPLETED"),
        )

    def check_connection(self, selected_models: list[str] | None = None) -> dict:
        """Check auth and selected model IDs through the provider catalog only.

        This makes no inference request, so it consumes no model tokens and
        cannot incur an inference charge.
        """
        key = self._api_key()
        if not key:
            catalog = {"result": "BLOCKED_EXTERNAL_DEPENDENCY", "http_status": None,
                       "message": "No credential configured", "model_ids": set(), "complete": False}
        else:
            url = (self.api_origin or settings.OPENAI_API_BASE_URL).rstrip("/") + self.model_catalog_path
            try:
                with httpx.Client(timeout=settings.AI_PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                    catalog = fetch_cursor_model_catalog(
                        client, url, {"Authorization": f"Bearer {key}"},
                        cursor_param=self.catalog_cursor_param,
                    )
            except httpx.TimeoutException:
                catalog = {"result": "FAIL", "http_status": None,
                           "message": "Provider request timed out", "model_ids": set(), "complete": False}
            except httpx.HTTPError as exc:
                catalog = {"result": "FAIL", "http_status": None,
                           "message": f"Network error ({type(exc).__name__})", "model_ids": set(), "complete": False}

        checks, compatibility = check_selected_models(catalog, selected_models or [])
        return {
            "result": catalog["result"],
            "http_status": catalog["http_status"],
            "message": catalog["message"],
            "model_count": len(catalog["model_ids"]) if catalog["http_status"] == 200 else None,
            "model_compatibility": compatibility,
            "selected_models": checks,
        }

    def test_connection(self) -> tuple[str, int | None, str]:
        """Backward-compatible connection check for callers without selections."""
        result = self.check_connection()
        return result["result"], result["http_status"], result["message"]


class KimiAdapter(OpenAIAdapter):
    provider = "kimi"
    api_origin = "https://api.moonshot.ai"

    def _api_key(self) -> str | None:
        return self._api_key_override


class DeepSeekAdapter(OpenAIAdapter):
    provider = "deepseek"
    api_origin = "https://api.deepseek.com"
    model_catalog_path = "/models"
    chat_completions_path = "/chat/completions"
    token_limit_field = "max_tokens"

    def _api_key(self) -> str | None:
        return self._api_key_override


class MistralAdapter(OpenAIAdapter):
    provider = "mistral"
    api_origin = "https://api.mistral.ai"
    token_limit_field = "max_tokens"

    def _api_key(self) -> str | None:
        return self._api_key_override


class GroqAdapter(OpenAIAdapter):
    provider = "groq"
    api_origin = "https://api.groq.com/openai"
    token_limit_field = "max_completion_tokens"

    def _api_key(self) -> str | None:
        return self._api_key_override


class GrokAdapter(OpenAIAdapter):
    provider = "xai"
    api_origin = "https://api.x.ai"
    token_limit_field = "max_tokens"

    def _api_key(self) -> str | None:
        return self._api_key_override


class TogetherAdapter(OpenAIAdapter):
    provider = "together"
    api_origin = "https://api.together.xyz"
    token_limit_field = "max_tokens"

    def _api_key(self) -> str | None:
        return self._api_key_override


class FireworksAdapter(OpenAIAdapter):
    provider = "fireworks"
    api_origin = "https://api.fireworks.ai/inference"
    token_limit_field = "max_tokens"

    def _api_key(self) -> str | None:
        return self._api_key_override


def _int_or_none(value) -> int | None:  # noqa: ANN001
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _str_or_none(value) -> str | None:  # noqa: ANN001
    return str(value)[:200] if isinstance(value, str) and value else None


def _http_error(status_code: int, request_id: str | None) -> AdapterError:
    # Only the status code is surfaced — never the provider body, which may echo the prompt.
    if status_code in (401, 403):
        return AdapterError(error_code="auth_failed", status=AIExecutionStatus.FAILED, retryable=False,
                            provider_request_id=request_id,
                            safe_message=f"Provider rejected the credential (HTTP {status_code})")
    if status_code == 402:
        return AdapterError(error_code="quota_exhausted", status=AIExecutionStatus.FAILED, retryable=False,
                            provider_request_id=request_id, safe_message="Provider quota or credit exhausted (HTTP 402)")
    if status_code == 429:
        # OpenAI uses 429 both for rate limiting and for an exhausted quota; the body would say which, but the
        # body is never read. Treated as retryable, which the ledger's reservation already protects against.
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


register_adapter(OpenAIAdapter())
