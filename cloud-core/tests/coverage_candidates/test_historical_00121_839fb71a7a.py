"""Regression tests for the DNS validation contract of URL ingestion."""

import socket

import pytest

from app.ingestion import url_source


def _sockaddr(address: str):
    return (socket.AF_INET6 if ":" in address else socket.AF_INET,
            socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 0))


def test_resolves_hostname_and_returns_first_address(monkeypatch):
    calls = []
    answers = [_sockaddr("93.184.216.34"), _sockaddr("1.1.1.1")]

    def fake_getaddrinfo(hostname, port, *, proto):
        calls.append((hostname, port, proto))
        return answers

    monkeypatch.setattr(url_source.socket, "getaddrinfo", fake_getaddrinfo)

    result = url_source.resolve_and_validate("articles.example", 8443)

    assert result == "93.184.216.34"
    assert calls == [("articles.example", 8443, socket.IPPROTO_TCP)]


@pytest.mark.parametrize(
    "address,reason",
    [
        ("10.2.3.4", "private network address"),
        ("169.254.169.254", "cloud metadata endpoint"),
        ("::ffff:127.0.0.1", "IPv4-mapped loopback address"),
    ],
)
def test_rejects_forbidden_address_in_any_dns_answer_without_echoing_it(
    monkeypatch, address, reason
):
    # The public record comes first to ensure the validator checks every answer.
    monkeypatch.setattr(
        url_source.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [_sockaddr("93.184.216.34"), _sockaddr(address)],
    )

    with pytest.raises(url_source.UrlRejected) as exc_info:
        url_source.resolve_and_validate("mixed.example", 443)

    assert reason in str(exc_info.value)
    assert address not in str(exc_info.value)
    assert exc_info.value.state == "blocked"
    assert exc_info.value.retryable is False


def test_dns_lookup_failure_becomes_safe_url_rejection(monkeypatch):
    def fail_lookup(hostname, port, *, proto):
        raise socket.gaierror(socket.EAI_NONAME, "name not known")

    monkeypatch.setattr(url_source.socket, "getaddrinfo", fail_lookup)

    with pytest.raises(url_source.UrlRejected, match="Hostname could not be resolved: name not known"):
        url_source.resolve_and_validate("missing.example", 80)


def test_dns_failure_without_message_uses_fallback(monkeypatch):
    def fail_lookup(hostname, port, *, proto):
        raise socket.gaierror(socket.EAI_FAIL, "")

    monkeypatch.setattr(url_source.socket, "getaddrinfo", fail_lookup)

    with pytest.raises(url_source.UrlRejected, match="Hostname could not be resolved: DNS failure"):
        url_source.resolve_and_validate("missing.example", 80)


def test_empty_dns_answer_is_rejected(monkeypatch):
    monkeypatch.setattr(url_source.socket, "getaddrinfo", lambda *args, **kwargs: [])

    with pytest.raises(url_source.UrlRejected, match="Hostname resolved to no addresses"):
        url_source.resolve_and_validate("empty.example", 80)


def test_unparseable_dns_address_is_rejected(monkeypatch):
    monkeypatch.setattr(
        url_source.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [_sockaddr("not-an-ip-address")],
    )

    with pytest.raises(url_source.UrlRejected, match="Hostname resolved to an unparseable address"):
        url_source.resolve_and_validate("malformed.example", 80)
