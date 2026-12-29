"""Allow-listed endpoint roots and URL validation for LLM adapters."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ProviderEndpoint:
    host: str
    prefix: str
    max_tokens_field: str = "max_tokens"


OPENAI_COMPATIBLE_ENDPOINTS = {
    "openai": ProviderEndpoint("api.openai.com", "/v1", "max_completion_tokens"),
    "google": ProviderEndpoint("generativelanguage.googleapis.com", "/v1beta/openai"),
    "gemini": ProviderEndpoint("generativelanguage.googleapis.com", "/v1beta/openai"),
    "google_gemini": ProviderEndpoint("generativelanguage.googleapis.com", "/v1beta/openai"),
    "gemini_api": ProviderEndpoint("generativelanguage.googleapis.com", "/v1beta/openai"),
    "deepseek": ProviderEndpoint("api.deepseek.com", ""),
    "gapgpt": ProviderEndpoint("api.gapgpt.app", "/v1"),
    "mistral": ProviderEndpoint("api.mistral.ai", "/openai/v1"),
    "groq": ProviderEndpoint("api.groq.com", "/openai/v1"),
    "together": ProviderEndpoint("api.together.ai", "/v1"),
    "together_ai": ProviderEndpoint("api.together.ai", "/v1"),
    "fireworks": ProviderEndpoint("api.fireworks.ai", "/inference/v1"),
    "fireworks_ai": ProviderEndpoint("api.fireworks.ai", "/inference/v1"),
}

XAI_ENDPOINTS = {
    key: ProviderEndpoint("api.x.ai", "/v1")
    for key in ("xai", "x_ai", "xai_grok", "x_ai_grok", "grok")
}

ANTHROPIC_ENDPOINTS = {
    "anthropic": ProviderEndpoint("api.anthropic.com", "/v1"),
    "claude": ProviderEndpoint("api.anthropic.com", "/v1"),
}

PERPLEXITY_ENDPOINTS = {
    "perplexity": ProviderEndpoint("api.perplexity.ai", "/v1"),
    "perplexity_ai": ProviderEndpoint("api.perplexity.ai", "/v1"),
}


def validated_provider_root(
    configured: str | None,
    endpoint: ProviderEndpoint,
) -> tuple[str, str] | None:
    """Accept only the provider's canonical HTTPS origin and API prefix."""
    if configured:
        try:
            parsed = urlsplit(configured.strip())
            path = parsed.path.rstrip("/")
            if (
                parsed.scheme.lower() != "https"
                or parsed.hostname != endpoint.host
                or parsed.username
                or parsed.password
                or parsed.port is not None
                or parsed.query
                or parsed.fragment
                or path not in ("", endpoint.prefix)
            ):
                return None
        except ValueError:
            return None
    return f"https://{endpoint.host}", endpoint.prefix
