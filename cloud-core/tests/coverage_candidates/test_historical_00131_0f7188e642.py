from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import support_channel_service as channels


def _configured(monkeypatch, *, version="v27.0"):
    monkeypatch.setattr(channels, "_require_configured", lambda _channel: None)
    secrets = {
        "WHATSAPP_PHONE_NUMBER_ID": "phone-1",
        "WHATSAPP_ACCESS_TOKEN": "wa-token",
    }
    monkeypatch.setattr(channels, "_secret", lambda name: secrets[name])
    monkeypatch.setattr(channels.settings, "WHATSAPP_GRAPH_API_VERSION", version)


def _link(now):
    return SimpleNamespace(
        external_chat_id="15550001",
        last_inbound_at=now,
    )


def test_whatsapp_media_sends_uploaded_document_and_includes_caption(monkeypatch):
    now = datetime.now(timezone.utc)
    _configured(monkeypatch)
    uploads, sends = [], []
    monkeypatch.setattr(
        channels,
        "_request_multipart_json",
        lambda url, **kwargs: uploads.append((url, kwargs)) or {"id": "media-9"},
    )
    monkeypatch.setattr(
        channels,
        "_request_json",
        lambda url, payload, headers=None: sends.append((url, payload, headers))
        or {"messages": [{"id": "wamid-9"}]},
    )
    attachment = {"filename": "proof.txt", "content_type": "text/plain", "data": b"proof"}

    result = channels._whatsapp_send_media(_link(now), attachment, now, caption="caption")

    assert result == "wamid-9"
    upload_url, upload = uploads[0]
    assert upload_url == "https://graph.facebook.com/v27.0/phone-1/media"
    assert upload["fields"] == {"messaging_product": "whatsapp", "type": "text/plain"}
    assert upload["filename"] == "proof.txt"
    assert upload["content_type"] == "text/plain"
    assert upload["data"] == b"proof"
    assert upload["headers"] == {"Authorization": "Bearer wa-token"}
    message_url, payload, headers = sends[0]
    assert message_url == "https://graph.facebook.com/v27.0/phone-1/messages"
    assert headers == {"Authorization": "Bearer wa-token"}
    assert payload == {
        "messaging_product": "whatsapp",
        "to": "15550001",
        "type": "document",
        "document": {"id": "media-9", "filename": "proof.txt", "caption": "caption"},
    }


@pytest.mark.parametrize(
    ("mime", "media_type", "attachment"),
    [
        ("image/png", "image", {"id": "uploaded"}),
        ("video/mp4", "video", {"id": "uploaded"}),
        ("audio/ogg", "audio", {"id": "uploaded"}),
        ("application/pdf", "document", {"id": "uploaded", "filename": "file.pdf"}),
    ],
)
def test_whatsapp_media_payload_caption_rules(monkeypatch, mime, media_type, attachment):
    now = datetime.now(timezone.utc)
    _configured(monkeypatch)
    monkeypatch.setattr(channels, "_request_multipart_json", lambda *_args, **_kwargs: {"id": "uploaded"})
    sent = []
    monkeypatch.setattr(
        channels,
        "_request_json",
        lambda _url, payload, _headers=None: sent.append(payload) or {"messages": [{"id": "ok"}]},
    )
    item = {"filename": "file.pdf", "content_type": mime, "data": b"data"}

    assert channels._whatsapp_send_media(_link(now), item, now, caption="note") == "ok"
    assert sent[0]["type"] == media_type
    expected = dict(attachment)
    if media_type in ("image", "video", "document"):
        expected["caption"] = "note"
    assert sent[0][media_type] == expected


def test_whatsapp_media_audio_does_not_send_caption(monkeypatch):
    now = datetime.now(timezone.utc)
    _configured(monkeypatch)
    monkeypatch.setattr(channels, "_request_multipart_json", lambda *_args, **_kwargs: {"id": "audio-1"})
    sent = []
    monkeypatch.setattr(
        channels,
        "_request_json",
        lambda _url, payload, _headers=None: sent.append(payload) or {"messages": [{"id": "ok"}]},
    )

    channels._whatsapp_send_media(
        _link(now), {"filename": "voice.ogg", "content_type": "audio/ogg", "data": b"audio"},
        now, caption="not supported for audio",
    )

    assert sent[0]["audio"] == {"id": "audio-1"}


@pytest.mark.parametrize(
    ("last_inbound", "version", "upload_result", "send_result", "message"),
    [
        (None, "v27.0", {"id": "m"}, {"messages": [{"id": "sent"}]}, "active 24-hour"),
        ("old", "v27.0", {"id": "m"}, {"messages": [{"id": "sent"}]}, "active 24-hour"),
        ("now", "27.0", {"id": "m"}, {"messages": [{"id": "sent"}]}, "version is invalid"),
        ("now", "v27.0", {}, {"messages": [{"id": "sent"}]}, "uploaded media identifier"),
        ("now", "v27.0", {"id": 7}, {"messages": [{"id": "sent"}]}, "uploaded media identifier"),
        ("now", "v27.0", {"id": "m"}, {}, "did not accept the media message"),
        ("now", "v27.0", {"id": "m"}, {"messages": [None]}, "did not accept the media message"),
        ("now", "v27.0", {"id": "m"}, {"messages": [{"id": ""}]}, "did not accept the media message"),
    ],
)
def test_whatsapp_media_rejects_invalid_window_version_or_provider_response(
    monkeypatch, last_inbound, version, upload_result, send_result, message
):
    now = datetime.now(timezone.utc)
    if last_inbound == "old":
        inbound = now - timedelta(hours=25)
    elif last_inbound == "now":
        inbound = now
    else:
        inbound = None
    _configured(monkeypatch, version=version)
    calls = []
    monkeypatch.setattr(
        channels, "_request_multipart_json",
        lambda *_args, **_kwargs: calls.append("upload") or upload_result,
    )
    monkeypatch.setattr(
        channels, "_request_json",
        lambda *_args, **_kwargs: calls.append("send") or send_result,
    )

    with pytest.raises(channels.ChannelDeliveryError, match=message) as exc:
        channels._whatsapp_send_media(
            _link(inbound), {"filename": "file.bin", "content_type": "application/octet-stream", "data": b"x"}, now
        )

    assert exc.value.blocked is True
    if last_inbound is None or last_inbound == "old" or version != "v27.0":
        assert calls == []
    elif not upload_result.get("id") or not isinstance(upload_result.get("id"), str):
        assert calls == ["upload"]
    else:
        assert calls == ["upload", "send"]


def test_whatsapp_media_accepts_naive_inbound_timestamp(monkeypatch):
    now = datetime.now(timezone.utc)
    _configured(monkeypatch)
    sent = []
    monkeypatch.setattr(channels, "_request_multipart_json", lambda *_args, **_kwargs: {"id": "m"})
    monkeypatch.setattr(
        channels, "_request_json",
        lambda _url, payload, _headers=None: sent.append(payload) or {"messages": [{"id": 12}]},
    )

    assert channels._whatsapp_send_media(
        _link(now.replace(tzinfo=None)),
        {"filename": "x.png", "content_type": "image/png", "data": b"x"}, now,
    ) == "12"
    assert sent[0]["image"] == {"id": "m"}
