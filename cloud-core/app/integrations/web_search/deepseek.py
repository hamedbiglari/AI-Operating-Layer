"""DeepSeek's official Search API adapter for federated source discovery.

The adapter requests search metadata only (need_content=false). It never fetches
full page text; selected URLs go through AIOL's guarded ingestion flow.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

import httpx


ENDPOINT = "https://api.deepseek.com/v1/tools/search"
ALLOWED_HOST = "api.deepseek.com"
MAX_PAGE_SIZE = 50
TIMEOUT = httpx.Timeout(30.0, connect=5.0)


class DeepSeekSearchError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class DeepSeekSearchPage:
    items: list[dict]


class DeepSeekSearchProvider:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = api_key
        self.transport = transport

    def search(self, *, query: str, search_lang: str = "", count: int = 10) -> DeepSeekSearchPage:
        text = " ".join(str(query or "").split())
        language = str(search_lang or "").split("-", 1)[0].casefold()
        if language and re.fullmatch(r"[a-z]{2,3}", language) and not re.search(
            r"(?:^|\s)lang:[a-z,]+(?:$|\s)", text, re.IGNORECASE,
        ):
            localized = f"{text} lang:{language}"
            if len(localized) <= 128:
                text = localized
        if not text or len(text) > 128:
            raise DeepSeekSearchError("invalid_query", "DeepSeek Search accepts 1–128 characters per query.")
        size = max(1, min(int(count), MAX_PAGE_SIZE))
        if httpx.URL(ENDPOINT).host != ALLOWED_HOST:
            raise DeepSeekSearchError("configuration_error", "DeepSeek Search host is not allowed")
        try:
            with httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=False) as client:
                response = client.post(
                    ENDPOINT,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    },
                    json={"query": text, "count": size, "need_content": False},
                )
        except httpx.HTTPError as exc:
            raise DeepSeekSearchError("network_error", type(exc).__name__) from None
        if response.status_code in (401, 403):
            raise DeepSeekSearchError("auth_failed", "DeepSeek rejected the configured API key")
        if response.status_code == 402:
            raise DeepSeekSearchError("insufficient_balance", "DeepSeek account balance is insufficient")
        if response.status_code == 429:
            raise DeepSeekSearchError("rate_limited", "DeepSeek Search rate limit was reached")
        if response.status_code == 400:
            raise DeepSeekSearchError("invalid_query", "DeepSeek Search rejected the query")
        if response.status_code != 200:
            raise DeepSeekSearchError("provider_error", f"DeepSeek Search returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise DeepSeekSearchError("invalid_response", "DeepSeek Search returned invalid JSON") from None
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list):
            raise DeepSeekSearchError("invalid_response", "DeepSeek Search response has no results list")
        items = []
        for result in raw_results[:size]:
            if not isinstance(result, dict):
                continue
            url = result.get("url")
            if not isinstance(url, str) or not url.strip():
                continue
            items.append({
                "url": url.strip(),
                "title": str(result.get("title") or "")[:1000],
                "snippet": str(result.get("snippet") or "")[:1000],
                "page_age": result.get("date"),
                "position": len(items) + 1,
            })
        return DeepSeekSearchPage(items=items)
