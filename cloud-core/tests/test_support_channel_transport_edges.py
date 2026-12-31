"""Local transport tests for provider media security and multipart delivery."""
from __future__ import annotations

import io
import urllib.error
from datetime import datetime, timedelta, timezone
from email.message import Message
from types import SimpleNamespace

import pytest

from app.services import support_channel_service as channels


class _Headers(dict):
    def get_content_type(self):
        return self.get("Content-Type", "application/octet-stream").split(";", 1)[0]


class _Response(io.BytesIO):
    def __init__(self, data: bytes, *, url: str, headers=None):
        super().__init__(data)
        self._url = url
        self.headers = _Headers(headers or {})
        self.closed_by_service = False

    def geturl(self):
        return self._url

    def close(self):
        self.closed_by_service = True
        super().close()


class _Opener:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _http_error(url: str, code: int, *, location: str | None = None):
    headers = Message()
    if location:
        headers["Location"] = location
    return urllib.error.HTTPError(url, code, "provider response", headers, io.BytesIO())


def test_media_hosts_and_urls_fail_closed_for_credentials_ports_and_redirect_hosts():
    assert channels._allowed_media_host("API.TELEGRAM.ORG.", channel="telegram")
    assert channels._allowed_media_host("lookaside.fbsbx.com", channel="whatsapp")
    assert channels._allowed_media_host("cdn.fbcdn.net", channel="whatsapp")
    assert channels._allowed_media_host("graph.facebook.com", channel="whatsapp")
    assert not channels._allowed_media_host("api.telegram.org", channel="whatsapp")
    assert not channels._allowed_media_host("attacker.fbcdn.net.evil.test", channel="whatsapp")
    for url, channel in (
        ("http://api.telegram.org/file", "telegram"),
        ("https://user@api.telegram.org/file", "telegram"),
        ("https://api.telegram.org:8443/file", "telegram"),
        ("https://evil.test/file", "telegram"),
        ("https://graph.facebook.com:444/file", "whatsapp"),
    ):
        with pytest.raises(channels.ChannelDeliveryError) as caught:
            channels._validate_media_url(url, channel=channel)
        assert caught.value.blocked is True
    with pytest.raises(channels.ChannelDeliveryError, match="invalid media URL"):
        channels._validate_media_url("https://api.telegram.org:bad/file", channel="telegram")
    assert channels._NoRedirectHandler().redirect_request(None, None, 302, "Found", None, "https://evil.test") is None


def test_media_download_revalidates_redirect_target_and_closes_response(monkeypatch):
    response = _Response(b"bytes", url="https://api.telegram.org/bot/file",
                         headers={"Content-Type": "application/octet-stream", "Content-Length": "5"})
    opener = _Opener([_http_error("https://api.telegram.org/start", 302, location="/bot/file"), response])
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: opener)
    payload, content_type = channels._download_provider_bytes(
        "https://api.telegram.org/start", channel="telegram", headers={"Authorization": "Bearer token"},
        max_bytes=8,
    )
    assert payload == b"bytes" and content_type == "application/octet-stream"
    assert [request.full_url for request, _ in opener.requests] == [
        "https://api.telegram.org/start", "https://api.telegram.org/bot/file",
    ]
    assert all(timeout == 15 for _, timeout in opener.requests)
    assert opener.requests[1][0].get_header("Authorization") == "Bearer token"
    assert response.closed_by_service is True

    bad_redirect = _Opener([_http_error("https://api.telegram.org/start", 302,
                                        location="https://evil.test/file")])
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: bad_redirect)
    with pytest.raises(channels.ChannelDeliveryError, match="untrusted") as blocked:
        channels._download_provider_bytes("https://api.telegram.org/start", channel="telegram")
    assert blocked.value.blocked is True and len(bad_redirect.requests) == 1


def test_media_download_rejects_the_fourth_same_host_redirect(monkeypatch):
    domain = "https://api.telegram.org"
    opener = _Opener([_http_error(f"{domain}/hop-{i}", 302, location=f"/hop-{i + 1}") for i in range(4)])
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(channels.ChannelDeliveryError, match="media redirect was rejected") as blocked:
        channels._download_provider_bytes(f"{domain}/hop-0", channel="telegram")
    assert blocked.value.blocked
    assert [request.full_url for request, _ in opener.requests] == [f"{domain}/hop-{i}" for i in range(4)]


@pytest.mark.parametrize(
    "outcome,headers,max_bytes,match,blocked",
    [
        (_http_error("https://api.telegram.org/f", 404), {}, 8, "HTTP 404", True),
        (_http_error("https://api.telegram.org/f", 429), {}, 8, "HTTP 429", False),
        (_http_error("https://api.telegram.org/f", 503), {}, 8, "HTTP 503", False),
        (urllib.error.URLError("offline"), {}, 8, "temporarily unreachable", False),
        (TimeoutError("late"), {}, 8, "temporarily unreachable", False),
        (_Response(b"x", url="https://api.telegram.org/f", headers={"Content-Length": "nope"}),
         {}, 8, "invalid media size", True),
        (_Response(b"x", url="https://api.telegram.org/f", headers={"Content-Length": "10"}),
         {}, 8, "exceeds", True),
        (_Response(b"12345", url="https://api.telegram.org/f"), {}, 4, "exceeds", True),
        (_Response(b"", url="https://api.telegram.org/f"), {}, 8, "empty attachment", True),
    ],
)
def test_media_download_classifies_provider_failures_and_size_edges(monkeypatch, outcome, headers, max_bytes, match, blocked):
    opener = _Opener([outcome])
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(channels.ChannelDeliveryError, match=match) as caught:
        channels._download_provider_bytes("https://api.telegram.org/f", channel="telegram",
                                          headers=headers, max_bytes=max_bytes)
    assert caught.value.blocked is blocked


def test_media_metadata_json_and_filename_content_size_and_hash_validation(monkeypatch):
    assert channels._safe_media_content_type(" Image/PNG ; charset=binary") == "image/png"
    assert channels._safe_media_content_type("text/plain\r\nX-Bad: x") == "application/octet-stream"
    assert channels._safe_media_filename("../../ bad\nname.txt", "fallback") == "badname.txt"
    assert channels._safe_media_filename("/", "fallback") == "fallback"
    for value in (None, 1, "22"):
        assert channels._validate_reported_media_size(value) is None
    for value in ("invalid", 0, -4, channels.MAX_SUPPORT_ATTACHMENT_BYTES + 1):
        with pytest.raises(channels.ChannelDeliveryError):
            channels._validate_reported_media_size(value)
    digest = __import__("hashlib").sha256(b"payload").digest()
    assert channels._media_hash_matches(None, b"payload")
    assert channels._media_hash_matches(digest.hex(), b"payload")
    assert channels._media_hash_matches(__import__("base64").b64encode(digest).decode(), b"payload")
    assert channels._media_hash_matches(__import__("base64").urlsafe_b64encode(digest).decode().rstrip("="), b"payload")
    assert not channels._media_hash_matches("wrong", b"payload")

    monkeypatch.setattr(channels, "_download_provider_bytes", lambda *_a, **_kw: (b'{"ok":true}', None))
    assert channels._provider_get_json("https://api.telegram.org/meta", channel="telegram") == {"ok": True}
    for raw in (b"\xff", b"[]", b"invalid"):
        monkeypatch.setattr(channels, "_download_provider_bytes", lambda *_a, raw=raw, **_kw: (raw, None))
        with pytest.raises(channels.ChannelDeliveryError, match="invalid media metadata"):
            channels._provider_get_json("https://api.telegram.org/meta", channel="telegram")


def test_media_reference_parsers_preserve_provider_type_defaults_and_ignore_unknowns():
    assert channels.telegram_media_reference({"message_id": 9, "photo": []}) is None
    assert channels.telegram_media_reference({"sticker": {"file_id": "x"}}) is None
    animation = channels.telegram_media_reference({"message_id": 3, "animation": {"file_id": "a"}})
    assert animation == {"kind": "animation", "file_id": "a", "filename": "telegram-animation-3.gif",
                         "content_type": "image/gif"}
    document = channels.telegram_media_reference({"document": {"file_id": 1, "file_name": "x.pdf"}})
    assert document["content_type"] == "application/pdf" and document["filename"] == "x.pdf"

    assert channels.whatsapp_media_reference({"type": "sticker", "sticker": {"id": "x"}}) is None
    assert channels.whatsapp_media_reference({"type": "document", "document": {}}) is None
    image = channels.whatsapp_media_reference({"type": "image", "image": {"id": 17, "sha256": "digest"}})
    assert image == {"kind": "image", "media_id": "17", "filename": "whatsapp-image-17.jpg",
                     "content_type": "application/octet-stream", "sha256": "digest"}


def test_multipart_transport_sends_bytes_and_maps_http_and_parse_failures(monkeypatch):
    success = _Response(b'{"ok":true}', url="https://provider.test/send",
                        headers={"Content-Type": "application/json"})
    opener = _Opener([success])
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_: opener)
    result = channels._request_multipart_json(
        "https://provider.test/send", fields={"chat_id": "42"}, file_field="document",
        filename="note.txt", content_type="text/plain", data=b"private bytes",
        headers={"X-Test": "yes"},
    )
    assert result == {"ok": True}
    request, timeout = opener.requests[0]
    assert timeout == 20 and request.get_method() == "POST"
    assert request.get_header("X-test") == "yes"
    assert b"name=\"chat_id\"" in request.data and b"name=\"document\"" in request.data
    assert b"private bytes" in request.data and b"filename=\"note.txt\"" in request.data

    for outcome, match, blocked in (
        (_http_error("https://provider.test/send", 400), "HTTP 400", True),
        (_http_error("https://provider.test/send", 503), "HTTP 503", False),
        (urllib.error.URLError("offline"), "unreachable", False),
        (TimeoutError("late"), "timed out", False),
        (_Response(b"[]", url="https://provider.test/send"), "invalid response", True),
        (_Response(b"{bad", url="https://provider.test/send"), "invalid response", True),
    ):
        monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_a, outcome=outcome: _Opener([outcome]))
        with pytest.raises(channels.ChannelDeliveryError, match=match) as caught:
            channels._request_multipart_json("https://provider.test/send", fields={}, file_field="file",
                                             filename="a.bin", content_type="application/octet-stream", data=b"x")
        assert caught.value.blocked is blocked


def test_provider_media_sends_follow_channel_contract(monkeypatch):
    now = datetime.now(timezone.utc)
    link = SimpleNamespace(channel="whatsapp", external_chat_id="15550001", last_inbound_at=now)
    monkeypatch.setattr(channels, "_require_configured", lambda _channel: None)
    monkeypatch.setattr(channels, "_secret", lambda name: {"TELEGRAM_BOT_TOKEN": "tg-token",
                                                              "WHATSAPP_PHONE_NUMBER_ID": "phone-1",
                                                              "WHATSAPP_ACCESS_TOKEN": "wa-token"}[name])
    multipart, messages = [], []
    monkeypatch.setattr(channels, "_request_multipart_json", lambda url, **kwargs:
                        multipart.append((url, kwargs)) or {"id": "media-9"})
    monkeypatch.setattr(channels, "_request_json", lambda url, payload, headers=None:
                        messages.append((url, payload, headers)) or {"messages": [{"id": "wamid-9"}]})

    sent = channels._whatsapp_send_media(link, {"filename": "proof.txt", "content_type": "text/plain",
                                                 "data": b"proof"}, now, caption="caption")
    assert sent == "wamid-9"
    upload_url, upload_args = multipart[-1]
    assert upload_url == "https://graph.facebook.com/v27.0/phone-1/media"
    assert upload_args["headers"] == {"Authorization": "Bearer wa-token"}
    assert upload_args["fields"] == {"messaging_product": "whatsapp", "type": "text/plain"}
    message_url, payload, headers = messages[-1]
    assert message_url.endswith("/phone-1/messages") and headers["Authorization"] == "Bearer wa-token"
    assert payload["type"] == "document" and payload["document"] == {
        "id": "media-9", "filename": "proof.txt", "caption": "caption",
    }

    monkeypatch.setattr(channels, "_request_multipart_json", lambda *_a, **_kw: {"ok": True, "result": {"message_id": 11}})
    assert channels._telegram_send_document("chat-1", {
        "filename": "report.pdf", "content_type": "application/pdf", "data": b"pdf",
    }) == "11"

    for mime, expected in (("image/png", "image"), ("video/mp4", "video"), ("audio/ogg", "audio"),
                           ("application/pdf", "document")):
        assert channels._whatsapp_media_type(mime) == expected
    assert channels._whatsapp_service_window_open(
        SimpleNamespace(last_inbound_at=now.replace(tzinfo=None)), now,
    )
    assert not channels._whatsapp_service_window_open(
        SimpleNamespace(last_inbound_at=now - timedelta(hours=25)), now,
    )


def test_channel_notice_helpers_split_long_messages_and_use_bounded_window(monkeypatch):
    from app.api.v1 import support_channels as api

    text = "paragraph one\n" + ("x" * 8000) + "\nparagraph three"
    parts = channels._split_text(text, max_units=3500)
    assert "".join(parts) == text and len(parts) >= 3 and all(len(part) <= 3500 for part in parts)
    assert channels._split_text("") == [""]

    calls = []
    monkeypatch.setattr(channels, "send_telegram_notice", lambda recipient, body: calls.append((recipient, body)))
    monkeypatch.setattr(channels, "send_whatsapp_notice", lambda recipient, body, now=None:
                        calls.append((recipient, body, now)))
    channels.send_telegram_notice("tg-1", "hello")
    event_time = datetime.now(timezone.utc)
    channels.send_whatsapp_notice("wa-1", "سلام", now=event_time)
    assert calls == [("tg-1", "hello"), ("wa-1", "سلام", event_time)]

    sent = []
    monkeypatch.setattr(channels, "send_telegram_notice", lambda *_: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(api.channels, "send_telegram_notice", lambda recipient, body: sent.append((recipient, body)))
    monkeypatch.setattr(api.channels, "send_whatsapp_notice", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("offline")))
    api._safe_notice("telegram", "tg-2", "courtesy message")
    api._safe_notice("whatsapp", "wa-2", "courtesy message", now=event_time)
    assert sent == [("tg-2", "courtesy message")]
