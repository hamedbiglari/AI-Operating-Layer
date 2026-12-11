"""Deterministic contract tests for metadata-only web search adapters."""
import json

import httpx
import pytest

from app.integrations.web_search.exa import ExaSearchError, ExaSearchProvider
from app.integrations.web_search.tavily import TavilySearchError, TavilySearchProvider


def test_exa_sends_lite_metadata_request_and_normalizes_results():
    captured = []

    def respond(request):
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": " https://example.org/saffron ",
                        "title": "Saffron",
                        "publishedDate": "2026-10-01",
                    },
                    {"url": "javascript:alert(1)", "title": "ignored"},
                    None,
                ],
                "costDollars": {"total": "0.025"},
            },
            request=request,
        )

    page = ExaSearchProvider(
        " test-key ",
        transport=httpx.MockTransport(respond),
    ).search(query="  saffron\n health  ", count=1000, country="us")

    request = captured[0]
    body = json.loads(request.content)
    assert request.headers["x-api-key"] == "test-key"
    assert body == {
        "query": "saffron health",
        "type": "lite",
        "numResults": 100,
        "userLocation": {"country": "US"},
    }
    assert page.items == [
        {
            "url": "https://example.org/saffron",
            "title": "Saffron",
            "page_age": "2026-10-01",
            "position": 1,
        }
    ]
    assert page.estimated_cost_usd == 0.025


def test_exa_omits_location_for_all_countries():
    captured = []

    def respond(request):
        captured.append(request)
        return httpx.Response(200, json={"results": []}, request=request)

    ExaSearchProvider(
        "key",
        transport=httpx.MockTransport(respond),
    ).search(query="saffron", country="ALL")

    assert "userLocation" not in json.loads(captured[0].content)


def test_exa_rejects_empty_query_before_network_request():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"results": []}, request=request)

    with pytest.raises(ExaSearchError) as error:
        ExaSearchProvider(
            "key",
            transport=httpx.MockTransport(respond),
        ).search(query="  \n ")

    assert error.value.kind == "invalid_query"
    assert calls == []


@pytest.mark.parametrize(
    ("status_code", "kind"),
    [
        (400, "invalid_query"),
        (401, "auth_failed"),
        (403, "auth_failed"),
        (402, "insufficient_balance"),
        (429, "rate_limited"),
        (503, "provider_error"),
    ],
)
def test_exa_maps_provider_http_errors_without_exposing_response_body(status_code, kind):
    def respond(request):
        return httpx.Response(status_code, json={"detail": "private provider detail"}, request=request)

    with pytest.raises(ExaSearchError) as error:
        ExaSearchProvider(
            "key",
            transport=httpx.MockTransport(respond),
        ).search(query="saffron")

    assert error.value.kind == kind
    assert "private provider detail" not in str(error.value)


def test_exa_rejects_malformed_success_response():
    def respond(request):
        return httpx.Response(200, text="not-json", request=request)

    with pytest.raises(ExaSearchError) as error:
        ExaSearchProvider(
            "key",
            transport=httpx.MockTransport(respond),
        ).search(query="saffron")

    assert error.value.kind == "invalid_response"


def test_tavily_sends_basic_short_excerpt_request_and_normalizes_results():
    captured = []
    raw_content = "x" * 5000

    def respond(request):
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.org/saffron",
                        "title": "Saffron",
                        "content": f"  {raw_content}  \n",
                        "published_date": "2026-10-01",
                        "raw_content": "must not be returned",
                    },
                    {"url": "ftp://example.org/file", "title": "ignored"},
                ],
                "usage": {"credits": 2},
            },
            request=request,
        )

    page = TavilySearchProvider(
        "test-key",
        transport=httpx.MockTransport(respond),
    ).search(query=" saffron\thealth ", search_lang="fa-IR", count=500)

    request = captured[0]
    body = json.loads(request.content)
    assert request.headers["Authorization"] == "Bearer test-key"
    assert body["query"] == "saffron health"
    assert body["search_depth"] == "basic"
    assert body["chunks_per_source"] == 1
    assert body["max_results"] == 20
    assert body["language"] == "fa"
    assert body["include_answer"] is False
    assert body["include_raw_content"] is False
    assert body["include_images"] is False
    assert page.items == [
        {
            "url": "https://example.org/saffron",
            "title": "Saffron",
            "snippet": raw_content[:4000],
            "page_age": "2026-10-01",
            "position": 1,
        }
    ]
    assert "raw_content" not in page.items[0]
    assert page.credits_used == 2


def test_tavily_rejects_empty_query_before_network_request():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"results": []}, request=request)

    with pytest.raises(TavilySearchError) as error:
        TavilySearchProvider(
            "key",
            transport=httpx.MockTransport(respond),
        ).search(query="   ")

    assert error.value.kind == "invalid_query"
    assert calls == []


@pytest.mark.parametrize(
    ("status_code", "kind"),
    [
        (400, "invalid_query"),
        (401, "auth_failed"),
        (403, "auth_failed"),
        (402, "insufficient_balance"),
        (432, "insufficient_balance"),
        (429, "rate_limited"),
        (503, "provider_error"),
    ],
)
def test_tavily_maps_provider_http_errors_without_exposing_response_body(status_code, kind):
    def respond(request):
        return httpx.Response(status_code, json={"detail": "private provider detail"}, request=request)

    with pytest.raises(TavilySearchError) as error:
        TavilySearchProvider(
            "key",
            transport=httpx.MockTransport(respond),
        ).search(query="saffron")

    assert error.value.kind == kind
    assert "private provider detail" not in str(error.value)


def test_tavily_rejects_malformed_success_response():
    def respond(request):
        return httpx.Response(200, text="not-json", request=request)

    with pytest.raises(TavilySearchError) as error:
        TavilySearchProvider(
            "key",
            transport=httpx.MockTransport(respond),
        ).search(query="saffron")

    assert error.value.kind == "invalid_response"
