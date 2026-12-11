"""Tavily Search API adapter for short-excerpt source discovery.

Requests basic search with one short content chunk, no generated answer, and no
raw-page content. Selected URLs are read later through AIOL's guarded ingestion.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


ENDPOINT = "https://api.tavily.com/search"
ALLOWED_HOST = "api.tavily.com"
MAX_PAGE_SIZE = 20
MAX_SNIPPET_LENGTH = 4_000
TIMEOUT = httpx.Timeout(30.0, connect=5.0)


class TavilySearchError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class TavilySearchPage:
    items: list[dict[str, Any]]
    credits_used: int | None = None


class TavilySearchProvider:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Tavily Search API key is required")
        self.api_key = api_key.strip()
        self.transport = transport

    def search(self, *, query: str, search_lang: str = "en", count: int = 10) -> TavilySearchPage:
        text = " ".join(str(query or "").split())
        if not text:
            raise TavilySearchError("invalid_query", "Tavily Search requires a non-empty query.")
        size = max(1, min(int(count), MAX_PAGE_SIZE))
        if httpx.URL(ENDPOINT).host != ALLOWED_HOST:
            raise TavilySearchError("configuration_error", "Tavily Search host is not allowed")
        language = str(search_lang or "en").split("-", 1)[0].strip().lower() or "en"
        body = {
            "query": text,
            "search_depth": "basic",
            "chunks_per_source": 1,
            "max_results": size,
            "topic": "general",
            "include_published_date": True,
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            "include_image_descriptions": False,
            "include_favicon": False,
            "language": language,
            "filter_by_language": False,
            "auto_parameters": False,
            "include_usage": True,
            "safe_search": True,
        }
        try:
            with httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=False) as client:
                response = client.post(
                    ENDPOINT,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
        except httpx.HTTPError as exc:
            raise TavilySearchError("network_error", type(exc).__name__) from None
        if response.status_code in (401, 403):
            raise TavilySearchError("auth_failed", "Tavily Search rejected the configured API key")
        if response.status_code in (402, 432):
            raise TavilySearchError("insufficient_balance", "Tavily account usage limit was reached")
        if response.status_code == 429:
            raise TavilySearchError("rate_limited", "Tavily Search rate limit was reached")
        if response.status_code == 400:
            raise TavilySearchError("invalid_query", "Tavily Search rejected the query")
        if response.status_code != 200:
            raise TavilySearchError("provider_error", f"Tavily Search returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise TavilySearchError("invalid_response", "Tavily Search returned invalid JSON") from None
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list):
            raise TavilySearchError("invalid_response", "Tavily Search response has no results list")

        items = []
        for result in raw_results[:size]:
            if not isinstance(result, dict):
                continue
            url = result.get("url")
            if not isinstance(url, str) or not url.strip().startswith(("https://", "http://")):
                continue
            snippet = " ".join(str(result.get("content") or "").split())
            items.append({
                "url": url.strip()[:4000],
                "title": str(result.get("title") or "")[:1000],
                "snippet": snippet[:MAX_SNIPPET_LENGTH],
                "page_age": str(result.get("published_date") or "")[:120] or None,
                "position": len(items) + 1,
            })

        credits = None
        usage = payload.get("usage") if isinstance(payload, dict) else None
        raw_credits = usage.get("credits") if isinstance(usage, dict) else None
        try:
            parsed_credits = int(raw_credits)
            if parsed_credits >= 0:
                credits = parsed_credits
        except (TypeError, ValueError):
            pass
        return TavilySearchPage(items=items, credits_used=credits)
