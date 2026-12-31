"""Brave Web Search API adapter used for human-facing source discovery.

This adapter returns ranked page metadata only. Full page content is fetched
later through AIOL's guarded URL-ingestion worker after a person selects a
result.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
MAX_PAGE_SIZE = 20
MAX_OFFSET = 9
SUGGEST_ENDPOINT = "https://api.search.brave.com/res/v1/suggest/search"
MAX_SUGGESTION_COUNT = 20
MAX_SUGGESTION_QUERY_LENGTH = 400


class BraveSearchError(RuntimeError):
    def __init__(self, message: str, *, kind: str = "unavailable", retry_after: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


@dataclass(frozen=True)
class BraveSearchPage:
    items: list[dict[str, Any]]
    more_results_available: bool


class BraveSearchProvider:
    """Small, fixed-endpoint client. User input can never select a host."""

    name = "brave"
    version = "web-search-v1"
    max_offset = MAX_OFFSET

    def __init__(self, api_key: str, *, timeout_seconds: float = 20.0) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Brave Search API key is required")
        self._api_key = api_key.strip()
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)

    def search(
        self,
        *,
        query: str,
        country: str,
        search_lang: str,
        count: int,
        offset: int,
    ) -> BraveSearchPage:
        if not 1 <= count <= MAX_PAGE_SIZE:
            raise ValueError(f"count must be between 1 and {MAX_PAGE_SIZE}")
        if not 0 <= offset <= MAX_OFFSET:
            raise ValueError(f"offset must be between 0 and {MAX_OFFSET}")
        try:
            response = httpx.get(
                ENDPOINT,
                headers={"X-Subscription-Token": self._api_key, "Accept": "application/json"},
                params={
                    "q": query,
                    "count": count,
                    "offset": offset,
                    "country": country,
                    "search_lang": search_lang,
                    "safesearch": "moderate",
                },
                timeout=self._timeout,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise BraveSearchError("Search provider timed out", kind="timeout") from None
        except httpx.HTTPError as exc:
            raise BraveSearchError(f"Search provider request failed ({type(exc).__name__})") from None

        if response.status_code in (401, 403):
            raise BraveSearchError("Search provider rejected the configured credential", kind="auth_failed")
        if response.status_code == 429:
            raw_retry_after = response.headers.get("Retry-After")
            retry_after = int(raw_retry_after) if raw_retry_after and raw_retry_after.isdigit() else None
            raise BraveSearchError("Search provider rate limit reached", kind="rate_limited", retry_after=retry_after)
        if response.status_code >= 500:
            raise BraveSearchError("Search provider is temporarily unavailable", kind="unavailable")
        if response.status_code >= 400:
            raise BraveSearchError(f"Search provider returned HTTP {response.status_code}", kind="provider_error")

        try:
            payload = response.json()
        except ValueError:
            raise BraveSearchError("Search provider returned invalid JSON", kind="provider_error") from None
        web = payload.get("web") if isinstance(payload, dict) else None
        results = web.get("results") if isinstance(web, dict) else None
        if not isinstance(results, list):
            raise BraveSearchError("Search provider response did not contain web results", kind="provider_error")

        items: list[dict[str, Any]] = []
        for position, result in enumerate(results, start=1):
            if not isinstance(result, dict):
                continue
            url = result.get("url")
            if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                continue
            items.append({
                "url": url[:4000],
                "title": str(result.get("title") or "")[:1000],
                "snippet": str(result.get("description") or "")[:12000],
                "page_age": str(result.get("page_age") or "")[:120] or None,
                "position": position,
            })
        query_data = payload.get("query") if isinstance(payload, dict) else None
        more = bool(query_data.get("more_results_available")) if isinstance(query_data, dict) else False
        return BraveSearchPage(items=items, more_results_available=more)

    def suggest(
        self,
        *,
        query: str,
        country: str,
        search_lang: str,
        count: int,
    ) -> list[str]:
        """Return related query suggestions without replacing the user's seed."""
        if not 1 <= count <= MAX_SUGGESTION_COUNT:
            raise ValueError(f"count must be between 1 and {MAX_SUGGESTION_COUNT}")
        if not query or len(query) > MAX_SUGGESTION_QUERY_LENGTH:
            raise ValueError(f"query must contain 1 to {MAX_SUGGESTION_QUERY_LENGTH} characters")
        params = {
            "q": query,
            "count": count,
            "lang": (search_lang.split("-", 1)[0] or "en"),
        }
        if country.upper() != "ALL":
            params["country"] = country.upper()
        try:
            response = httpx.get(
                SUGGEST_ENDPOINT,
                headers={"X-Subscription-Token": self._api_key, "Accept": "application/json"},
                params=params,
                timeout=self._timeout,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise BraveSearchError("Related query suggestions timed out", kind="timeout") from None
        except httpx.HTTPError as exc:
            raise BraveSearchError(
                f"Related query suggestion request failed ({type(exc).__name__})",
                kind="suggest_unavailable",
            ) from None

        if response.status_code == 401:
            raise BraveSearchError("Search provider rejected the configured credential", kind="auth_failed")
        if response.status_code == 403:
            raise BraveSearchError(
                "Related query suggestions are unavailable for this credential or plan",
                kind="suggest_unavailable",
            )
        if response.status_code == 429:
            raw_retry_after = response.headers.get("Retry-After")
            retry_after = int(raw_retry_after) if raw_retry_after and raw_retry_after.isdigit() else None
            raise BraveSearchError("Search provider rate limit reached", kind="rate_limited", retry_after=retry_after)
        if response.status_code >= 500:
            raise BraveSearchError("Search provider is temporarily unavailable", kind="unavailable")
        if response.status_code >= 400:
            raise BraveSearchError(
                "Related query suggestions are unavailable for this credential or request",
                kind="suggest_unavailable",
            )

        try:
            payload = response.json()
        except ValueError:
            raise BraveSearchError("Search provider returned invalid suggestion JSON", kind="provider_error") from None
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            raise BraveSearchError("Search provider response did not contain suggestions", kind="provider_error")

        suggestions: list[str] = []
        for result in results:
            if not isinstance(result, dict):
                continue
            value = result.get("query")
            if isinstance(value, str) and value.strip():
                suggestions.append(" ".join(value.split())[:600])
        return suggestions
