from types import SimpleNamespace

import pytest

from app.services.provenance_service import _public_url_provenance


def _conversion(warnings):
    return SimpleNamespace(warnings=warnings)


@pytest.mark.parametrize(
    "conversion",
    [None, _conversion(None), _conversion({}), _conversion({"url_provenance": None}),
     _conversion({"url_provenance": []})],
)
def test_public_url_provenance_returns_none_without_provenance_mapping(conversion):
    assert _public_url_provenance(conversion) is None


def test_public_url_provenance_normalizes_urls_and_filters_redirects():
    result = _public_url_provenance(_conversion({"url_provenance": {
        "requested_url": " HTTPS://Example.COM:443/start?q=1#fragment ",
        "normalized_url": "http://Example.com:80/path#discard",
        "final_url": "https://example.com:8443/final",
        "redirect_chain": [
            "https://EXAMPLE.com/a#fragment", "javascript:alert(1)", None,
            "http://example.com:bad/path", "http://example.com/b",
        ],
        "resolved_ip": "10.0.0.5",
    }}))

    assert result == {
        "requested_url": "https://example.com/start?q=1",
        "normalized_url": "http://example.com/path",
        "final_url": "https://example.com:8443/final",
        "redirect_chain": ["https://example.com/a", "http://example.com/b"],
    }
    assert "resolved_ip" not in result


@pytest.mark.parametrize(
    "field,value",
    [("requested_url", "ftp://example.com/file"),
     ("normalized_url", "https://[invalid"),
     ("final_url", "https://example.com:invalid/path"),
     ("requested_url", "  "),
     ("final_url", 42)],
)
def test_public_url_provenance_omits_invalid_url_fields(field, value):
    result = _public_url_provenance(_conversion({"url_provenance": {field: value}}))
    assert result is None


@pytest.mark.parametrize("redirect_chain", [None, "https://example.com", {"url": "https://example.com"}])
def test_public_url_provenance_omits_non_list_redirect_chain(redirect_chain):
    result = _public_url_provenance(_conversion({"url_provenance": {"redirect_chain": redirect_chain}}))
    assert result is None


def test_public_url_provenance_keeps_empty_filtered_redirect_list_when_it_is_a_list():
    result = _public_url_provenance(_conversion({"url_provenance": {"redirect_chain": ["mailto:a@example.com"]}}))
    assert result == {"redirect_chain": []}


@pytest.mark.parametrize("status_code", [100, 200, 599])
def test_public_url_provenance_accepts_in_range_integer_status_codes(status_code):
    assert _public_url_provenance(_conversion({"url_provenance": {"status_code": status_code}})) == {
        "status_code": status_code
    }


@pytest.mark.parametrize("status_code", [99, 600, True, False, 200.0, "200", None])
def test_public_url_provenance_omits_invalid_status_codes(status_code):
    assert _public_url_provenance(_conversion({"url_provenance": {"status_code": status_code}})) is None


def test_public_url_provenance_truncates_content_type_to_200_characters():
    value = "x" * 205
    assert _public_url_provenance(_conversion({"url_provenance": {"content_type": value}})) == {
        "content_type": "x" * 200
    }


@pytest.mark.parametrize("content_type", [None, 42, ["text/html"]])
def test_public_url_provenance_omits_non_string_content_type(content_type):
    assert _public_url_provenance(_conversion({"url_provenance": {"content_type": content_type}})) is None


@pytest.mark.parametrize("retrieved_bytes", [0, 1])
def test_public_url_provenance_accepts_nonnegative_integer_byte_counts(retrieved_bytes):
    assert _public_url_provenance(_conversion({"url_provenance": {"retrieved_bytes": retrieved_bytes}})) == {
        "retrieved_bytes": retrieved_bytes
    }


@pytest.mark.parametrize("retrieved_bytes", [-1, True, False, 1.0, "1", None])
def test_public_url_provenance_omits_invalid_byte_counts(retrieved_bytes):
    assert _public_url_provenance(_conversion({"url_provenance": {"retrieved_bytes": retrieved_bytes}})) is None


def test_public_url_provenance_keeps_only_valid_fields_from_mixed_metadata():
    result = _public_url_provenance(_conversion({"url_provenance": {
        "requested_url": "https://example.com/resource",
        "status_code": 302,
        "content_type": "text/html",
        "retrieved_bytes": 12,
        "resolved_ip": "192.0.2.1",
        "unexpected": "private metadata",
    }}))

    assert result == {
        "requested_url": "https://example.com/resource",
        "status_code": 302,
        "content_type": "text/html",
        "retrieved_bytes": 12,
    }
