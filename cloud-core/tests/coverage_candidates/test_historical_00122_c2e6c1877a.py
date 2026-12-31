import httpx
import pytest

from app.ingestion import url_source


def _mock_client(monkeypatch, handler):
    real_client = httpx.Client
    transport = httpx.MockTransport(handler)

    def factory(**kwargs):
        return real_client(transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", factory)


def test_fetch_url_rejects_declared_oversized_response(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/plain", "Content-Length": "6"}, content=b"123456"
    ))

    with pytest.raises(url_source.UrlRejected, match="exceeds the 5 byte limit"):
        url_source.fetch_url("https://example.org/item", max_bytes=5)


def test_fetch_url_rejects_stream_larger_than_limit_without_length_header(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/plain"}, content=b"123456"
    ))

    with pytest.raises(url_source.UrlRejected, match="exceeds the 5 byte limit"):
        url_source.fetch_url("https://example.org/item", max_bytes=5)


def test_fetch_url_rejects_unaccepted_content_type(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(
        200, headers={"Content-Type": "application/octet-stream"}, content=b"data"
    ))

    with pytest.raises(url_source.UrlRejected, match="Content-Type.*not accepted"):
        url_source.fetch_url("https://example.org/item")


def test_fetch_url_preserves_allowed_media_type_and_response_metadata(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(
        200,
        headers={
            "Content-Type": "Text/Plain; charset=utf-8",
            "ETag": '"revision-7"',
            "Last-Modified": "Mon, 14 Dec 2026 10:00:00 GMT",
            "Cache-Control": "max-age=60",
        },
        content=b"hello",
    ))

    result = url_source.fetch_url("https://example.org/item")

    assert result.content == b"hello"
    assert result.content_type == "text/plain"
    assert result.status_code == 200
    assert result.etag == '"revision-7"'
    assert result.last_modified == "Mon, 14 Dec 2026 10:00:00 GMT"
    assert result.cache_control == "max-age=60"
    assert result.resolved_ip == "93.184.216.34"
    assert result.final_url == "https://example.org/item"
    assert result.redirects == []


def test_fetch_url_rejects_redirect_without_location(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(302))

    with pytest.raises(url_source.UrlRejected, match="Redirect response carried no Location header"):
        url_source.fetch_url("https://example.org/item")


def test_fetch_url_accepts_empty_content_type_as_binary(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(200, content=b"binary"))

    result = url_source.fetch_url("https://example.org/item")

    assert result.content == b"binary"
    assert result.content_type == "application/octet-stream"
    assert result.status_code == 200


def test_fetch_url_rejects_declared_length_only_when_numeric_and_over_limit(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/plain", "Content-Length": "unknown"}, content=b"12345"
    ))

    result = url_source.fetch_url("https://example.org/item", max_bytes=5)

    assert result.content == b"12345"


def test_fetch_url_rejects_response_that_exceeds_limit_on_last_stream_chunk(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")

    class ChunkedResponse(httpx.Response):
        def iter_bytes(self, chunk_size=None):
            yield b"123"
            yield b"456"

    _mock_client(monkeypatch, lambda request: ChunkedResponse(
        200, headers={"Content-Type": "text/plain"}
    ))

    with pytest.raises(url_source.UrlRejected, match="exceeds the 5 byte limit"):
        url_source.fetch_url("https://example.org/item", max_bytes=5)


def test_fetch_url_rejects_after_redirect_limit(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "/next"})

    _mock_client(monkeypatch, handler)

    with pytest.raises(url_source.UrlRejected, match="Exceeded 3 redirects"):
        url_source.fetch_url("https://example.org/item")

    assert len(requests) == url_source.MAX_REDIRECTS + 1
