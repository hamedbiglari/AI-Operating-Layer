import pytest

from app.services.provenance_service import _safe_http_url


@pytest.mark.parametrize(
    "value",
    [None, 42, b"https://example.com", "", " \t\n"],
)
def test_safe_http_url_rejects_non_string_and_blank_values(value):
    assert _safe_http_url(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "ftp://example.com/file",
        "mailto:user@example.com",
        "http:///missing-host",
        "https://",
        "http://[invalid-ipv6]/path",
        "http://example.com:invalid/path",
    ],
)
def test_safe_http_url_rejects_unsupported_or_malformed_urls(value):
    assert _safe_http_url(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (" HTTP://Example.COM ", "http://example.com/"),
        ("https://Example.COM", "https://example.com/"),
        ("http://example.com:80/a?x=1#fragment", "http://example.com/a?x=1"),
        ("https://example.com:443/a#fragment", "https://example.com/a"),
        ("http://example.com:8080/a?x=1#fragment", "http://example.com:8080/a?x=1"),
        ("https://example.com:8443/a", "https://example.com:8443/a"),
        ("http://[2001:db8::1]:8080/a", "http://[2001:db8::1]:8080/a"),
        ("https://[2001:db8::1]/a", "https://[2001:db8::1]/a"),
    ],
)
def test_safe_http_url_normalizes_valid_http_urls(value, expected):
    assert _safe_http_url(value) == expected
