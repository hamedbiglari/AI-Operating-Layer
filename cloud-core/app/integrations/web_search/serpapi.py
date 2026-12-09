"""SerpApi adapter for federated search-engine result pages.

This is a paid third-party SERP service. It returns ranked public result metadata,
not official Google/Bing/Yahoo API responses or full page content.
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx


ENDPOINT = "https://serpapi.com/search.json"
ALLOWED_HOST = "serpapi.com"
ENGINE_IDS = {"google", "bing", "yahoo", "duckduckgo", "yandex", "baidu", "google_scholar"}
MAX_PAGE_SIZE = 100
ENGINE_PAGE_SIZES = {
    "google": 10, "google_scholar": 20,
    "bing": 10, "yahoo": 10, "duckduckgo": 10, "yandex": 10, "baidu": 50,
}
ENGINE_RESULT_LIMITS = {engine: 100 for engine in ENGINE_IDS}
TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class SerpApiError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass
class SerpApiPage:
    items: list[dict]
    more_results_available: bool


class SerpApiSearchProvider:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = api_key
        self.transport = transport

    @staticmethod
    def page_size(engine: str) -> int:
        return ENGINE_PAGE_SIZES.get(engine, 10)

    @staticmethod
    def result_limit(engine: str) -> int:
        return ENGINE_RESULT_LIMITS.get(engine, 100)

    def search(
        self, *, query: str, engine: str, country: str, search_lang: str,
        count: int = 10, offset: int = 0,
    ) -> SerpApiPage:
        if engine not in ENGINE_IDS:
            raise SerpApiError("invalid_engine", "Unsupported search engine")
        size = max(1, min(int(count), self.page_size(engine), MAX_PAGE_SIZE))
        start = max(0, int(offset))
        language = search_lang.split("-")[0].lower()
        region = country.lower()
        params = {"engine": engine, "api_key": self.api_key}
        if engine == "yahoo":
            params["p"] = query
        elif engine == "yandex":
            params["text"] = query
        else:
            params["q"] = query
        if engine == "google":
            if region != "all":
                params["gl"] = region
            params["hl"] = language
            params["start"] = start
        elif engine == "google_scholar":
            params["hl"] = language
            params["num"] = size
            params["start"] = start
        elif engine == "bing":
            if region != "all":
                params["mkt"] = f"{language}-{region.upper()}"
            params["first"] = start + 1
        elif engine == "yahoo":
            if region != "all":
                params["vc"] = region
            params["vl"] = f"lang_{language}"
            params["b"] = start + 1
        elif engine == "duckduckgo":
            params["kl"] = f"{region}-{language}" if region != "all" else "wt-wt"
            params["m"] = size
            params["start"] = start
        elif engine == "yandex":
            params["lang"] = language
            params["groups_on_page"] = size
            params["p"] = start // self.page_size(engine)
        elif engine == "baidu":
            params["pn"] = start
            params["rn"] = size
            params["ct"] = "2" if language.startswith("zh") else "1"
            params["ie"] = "utf-8"
            params["oe"] = "utf-8"
        if httpx.URL(ENDPOINT).host != ALLOWED_HOST:
            raise SerpApiError("configuration_error", "Search provider host is not allowed")
        try:
            with httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=False) as client:
                response = client.get(ENDPOINT, params=params)
        except httpx.HTTPError as exc:
            raise SerpApiError("network_error", type(exc).__name__) from None
        if response.status_code in (401, 403):
            raise SerpApiError("auth_failed", "SerpApi rejected the configured credential")
        if response.status_code == 429:
            raise SerpApiError("rate_limited", "SerpApi request limit was reached")
        if response.status_code != 200:
            raise SerpApiError("provider_error", f"SerpApi returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise SerpApiError("invalid_response", "SerpApi returned invalid JSON") from None
        if payload.get("error"):
            message = str(payload.get("error"))[:240]
            if "limit" in message.casefold() or "quota" in message.casefold():
                raise SerpApiError("rate_limited", message)
            raise SerpApiError("provider_error", message)
        items = payload.get("organic_results") or payload.get("organic_results_list") or []
        results = []
        for item in items:
            link = item.get("link") or item.get("url")
            if not link:
                continue
            snippet = item.get("snippet") or item.get("snippet_highlighted_words")
            if isinstance(snippet, list):
                snippet = " ".join(str(part) for part in snippet)
            if not snippet:
                publication = item.get("publication_info") or {}
                snippet = publication.get("summary") if isinstance(publication, dict) else None
            results.append({
                "url": link, "title": item.get("title"),
                "snippet": snippet,
                "page_age": item.get("date") or item.get("published_date"),
                "position": item.get("position") or len(results) + 1,
            })
        more_results = len(results) >= size and start + len(results) < self.result_limit(engine)
        return SerpApiPage(results[:size], more_results)
