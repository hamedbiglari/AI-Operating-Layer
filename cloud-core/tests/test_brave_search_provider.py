"""Contract tests for the fixed-endpoint Brave discovery adapter."""
from __future__ import annotations

import httpx
import pytest

from app.integrations.web_search import brave


class _Response:
    def __init__(self, status_code: int = 200, payload=None, headers=None, *, json_error=False):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("invalid json")
        return self._payload


def test_search_sends_bounded_query_and_filters_unusable_results(monkeypatch):
    captured = {}

    def get(url, **kwargs):
        captured.update(url=url, **kwargs)
        return _Response(payload={
            "query": {"more_results_available": True},
            "web": {"results": [
                {"url": "https://example.test/a", "title": "A", "description": "Fact", "page_age": "today"},
                None,
                {"url": "javascript:alert(1)", "title": "ignored"},
                {"url": "http://example.test/" + "x" * 4100, "title": "t" * 1200,
                 "description": "d" * 13000, "page_age": "a" * 140},
            ]},
        })

    monkeypatch.setattr(brave.httpx, "get", get)
    provider = brave.BraveSearchProvider(" secret ", timeout_seconds=3.0)
    page = provider.search(query="dose", country="US", search_lang="en", count=20, offset=9)

    assert captured["url"] == brave.ENDPOINT
    assert captured["headers"]["X-Subscription-Token"] == "secret"
    assert captured["params"] == {
        "q": "dose", "count": 20, "offset": 9, "country": "US",
        "search_lang": "en", "safesearch": "moderate",
    }
    assert captured["follow_redirects"] is False
    assert page.more_results_available is True
    assert [item["position"] for item in page.items] == [1, 4]
    assert page.items[0]["page_age"] == "today"
    assert page.items[1]["url"] == ("http://example.test/" + "x" * 4100)[:4000]
    assert len(page.items[1]["title"]) == 1000
    assert len(page.items[1]["snippet"]) == 12000
    assert page.items[1]["page_age"] == "a" * 120


@pytest.mark.parametrize("count,offset", [(0, 0), (21, 0), (1, -1), (1, 10)])
def test_search_rejects_out_of_range_provider_pagination(monkeypatch, count, offset):
    monkeypatch.setattr(brave.httpx, "get", lambda *_a, **_kw: pytest.fail("must validate before HTTP"))
    provider = brave.BraveSearchProvider("secret")
    with pytest.raises(ValueError):
        provider.search(query="q", country="US", search_lang="en", count=count, offset=offset)


def test_search_requires_key_and_maps_transport_failures(monkeypatch):
    with pytest.raises(ValueError, match="API key"):
        brave.BraveSearchProvider("  ")
    provider = brave.BraveSearchProvider("secret")

    def timeout(*_args, **_kwargs):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(brave.httpx, "get", timeout)
    with pytest.raises(brave.BraveSearchError) as timed_out:
        provider.search(query="q", country="US", search_lang="en", count=1, offset=0)
    assert timed_out.value.kind == "timeout"

    def disconnected(*_args, **_kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(brave.httpx, "get", disconnected)
    with pytest.raises(brave.BraveSearchError, match="ConnectError") as unavailable:
        provider.search(query="q", country="US", search_lang="en", count=1, offset=0)
    assert unavailable.value.kind == "unavailable"


@pytest.mark.parametrize(
    "response,kind,retry_after",
    [
        (_Response(401), "auth_failed", None),
        (_Response(403), "auth_failed", None),
        (_Response(429, headers={"Retry-After": "17"}), "rate_limited", 17),
        (_Response(429, headers={"Retry-After": "soon"}), "rate_limited", None),
        (_Response(503), "unavailable", None),
        (_Response(404), "provider_error", None),
        (_Response(200, json_error=True), "provider_error", None),
        (_Response(200, payload={"web": {"results": "not-list"}}), "provider_error", None),
    ],
)
def test_search_maps_provider_responses_without_losing_retry_metadata(monkeypatch, response, kind, retry_after):
    monkeypatch.setattr(brave.httpx, "get", lambda *_a, **_kw: response)
    provider = brave.BraveSearchProvider("secret")
    with pytest.raises(brave.BraveSearchError) as caught:
        provider.search(query="q", country="US", search_lang="en", count=1, offset=0)
    assert caught.value.kind == kind
    assert caught.value.retry_after == retry_after


def test_search_handles_non_object_payload_and_missing_optional_metadata(monkeypatch):
    monkeypatch.setattr(brave.httpx, "get", lambda *_a, **_kw: _Response(payload={
        "web": {"results": [
            {"url": "https://example.test/"},
            {"url": "mailto:a@example.test"},
        ]},
    }))
    page = brave.BraveSearchProvider("secret").search(
        query="q", country="US", search_lang="en", count=1, offset=0,
    )
    assert page.more_results_available is False
    assert page.items == [{
        "url": "https://example.test/", "title": "", "snippet": "",
        "page_age": None, "position": 1,
    }]

    monkeypatch.setattr(brave.httpx, "get", lambda *_a, **_kw: _Response(payload=["unexpected"]))
    with pytest.raises(brave.BraveSearchError, match="web results"):
        brave.BraveSearchProvider("secret").search(
            query="q", country="US", search_lang="en", count=1, offset=0,
        )
