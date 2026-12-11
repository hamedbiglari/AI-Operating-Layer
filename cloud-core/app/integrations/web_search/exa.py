"""Exa Search API adapter for metadata-only federated source discovery.

Uses Exa's Lite search mode without requesting page text or highlights. Selected
URLs are read later through AIOL's guarded ingestion flow.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any

import httpx


ENDPOINT = "https://api.exa.ai/search"
ALLOWED_HOST = "api.exa.ai"
MAX_PAGE_SIZE = 100
TIMEOUT = httpx.Timeout(30.0, connect=5.0)


class ExaSearchError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class ExaSearchPage:
    items: list[dict[str, Any]]
    estimated_cost_usd: float | None = None


class ExaSearchProvider:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Exa Search API key is required")
        self.api_key = api_key.strip()
        self.transport = transport

    def search(self, *, query: str, count: int = 10, country: str = "ALL") -> ExaSearchPage:
        text = " ".join(str(query or "").split())
        if not text:
            raise ExaSearchError("invalid_query", "Exa Search requires a non-empty query.")
        size = max(1, min(int(count), MAX_PAGE_SIZE))
        if httpx.URL(ENDPOINT).host != ALLOWED_HOST:
            raise ExaSearchError("configuration_error", "Exa Search host is not allowed")

        body: dict[str, Any] = {"query": text, "type": "lite", "numResults": size}
        region = str(country or "").strip().upper()
        if region != "ALL" and re.fullmatch(r"[A-Z]{2}", region):
            body["userLocation"] = {"country": region}
        try:
            with httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=False) as client:
                response = client.post(
                    ENDPOINT,
                    headers={
                        "x-api-key": self.api_key,
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
        except httpx.HTTPError as exc:
            raise ExaSearchError("network_error", type(exc).__name__) from None
        if response.status_code in (401, 403):
            raise ExaSearchError("auth_failed", "Exa Search rejected the configured API key")
        if response.status_code == 402:
            raise ExaSearchError("insufficient_balance", "Exa Search account has insufficient credits")
        if response.status_code == 429:
            raise ExaSearchError("rate_limited", "Exa Search rate limit was reached")
        if response.status_code == 400:
            raise ExaSearchError("invalid_query", "Exa Search rejected the query")
        if response.status_code != 200:
            raise ExaSearchError("provider_error", f"Exa Search returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise ExaSearchError("invalid_response", "Exa Search returned invalid JSON") from None
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list):
            raise ExaSearchError("invalid_response", "Exa Search response has no results list")

        items = []
        for result in raw_results[:size]:
            if not isinstance(result, dict):
                continue
            url = result.get("url")
            if not isinstance(url, str) or not url.strip().startswith(("https://", "http://")):
                continue
            items.append({
                "url": url.strip()[:4000],
                "title": str(result.get("title") or "")[:1000],
                "page_age": str(result.get("publishedDate") or "")[:120] or None,
                "position": len(items) + 1,
            })

        cost = None
        cost_report = payload.get("costDollars") if isinstance(payload, dict) else None
        raw_cost = cost_report.get("total") if isinstance(cost_report, dict) else None
        try:
            parsed_cost = float(raw_cost)
            if math.isfinite(parsed_cost) and parsed_cost >= 0:
                cost = parsed_cost
        except (TypeError, ValueError):
            pass
        return ExaSearchPage(items=items, estimated_cost_usd=cost)
