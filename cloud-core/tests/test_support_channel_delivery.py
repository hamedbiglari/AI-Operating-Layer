"""Durable inbound and outbound support-channel delivery behavior."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from sqlalchemy import select

from app.models.support_channel import SupportChannelLink, SupportChannelLinkToken, SupportChannelOutbox
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.services import support_channel_service as channels
from app.services.support_attachment_storage import SupportAttachmentStore


@pytest.fixture
def support_store(tmp_path, monkeypatch):
    import app.services.support_attachment_storage as storage

    store = SupportAttachmentStore(tmp_path / "private-support")
    monkeypatch.setattr(storage, "_store", store)
    return store


@pytest.fixture
def channel_settings(monkeypatch):
    values = {
        "PUBLIC_BASE_URL": "https://support.example",
        "API_V1_PREFIX": "/api/v1",
        "TELEGRAM_BOT_USERNAME": "aiol_support_bot",
        "TELEGRAM_BOT_TOKEN": "fixture-token",
        "TELEGRAM_WEBHOOK_SECRET": "s" * 32,
        "WHATSAPP_APP_SECRET": "a" * 40,
        "WHATSAPP_ACCESS_TOKEN": "fixture-access",
        "WHATSAPP_VERIFY_TOKEN": "verify-me",
        "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
        "WHATSAPP_BUSINESS_PHONE": "+1 202 555 0100",
        "WHATSAPP_GRAPH_API_VERSION": "v27.0",
    }
    for key, value in values.items():
        monkeypatch.setattr(channels.settings, key, value)


def _outbox(db, account, *, provider="telegram", attempts=0, revoked=False):
    user = db.get(User, uuid.UUID(account["user"]["id"]))
    now = datetime.now(timezone.utc)
    link = SupportChannelLink(
        organization_id=user.organization_id, user_id=user.id, channel=provider,
        external_chat_id=f"external-{uuid.uuid4().hex}", linked_at=now,
        revoked_at=now if revoked else None,
    )
    db.add(link)
    db.flush()
    ticket = SupportTicket(
        organization_id=user.organization_id, user_id=user.id, subject="Channel delivery",
        category="technical", priority="normal", status="waiting_on_admin", language="en",
        last_message_at=now, channel_provider=provider, channel_link_id=link.id,
    )
    db.add(ticket)
    db.flush()
    message = SupportTicketMessage(
        organization_id=user.organization_id, ticket_id=ticket.id, author_user_id=user.id,
        author_kind="platform_admin", source="dashboard", body="A reply from support.",
    )
    db.add(message)
    db.flush()
    row = SupportChannelOutbox(
        organization_id=user.organization_id, message_id=message.id, link_id=link.id,
        provider=provider, status="pending", attempts=attempts,
        next_attempt_at=now - timedelta(minutes=1),
    )
    db.add(row)
    db.flush()
    return user, link, ticket, message, row


def test_inbound_validation_attachment_and_reuse_of_open_ticket(db_session, register_org, support_store):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    link = SupportChannelLink(
        organization_id=user.organization_id, user_id=user.id, channel="whatsapp",
        external_chat_id="inbound-100", linked_at=now,
    )
    db_session.add(link)
    db_session.flush()

    assert channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="empty", text="  ",
    ) == {"state": "empty"}
    assert channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="too-long", text="x" * 8001,
    ) == {"state": "too_long"}
    assert channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="bad-bytes", text="", attachment={"data": "not-bytes"},
    ) == {"state": "invalid_attachment"}
    assert channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="big-file", text="", attachment={"data": b"x" * (5 * 1024 * 1024 + 1)},
    ) == {"state": "attachment_too_large"}
    assert channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="", external_user_id="100",
        external_message_id="invalid", text="valid",
    ) == {"state": "invalid"}
    assert channels.ingest_text_message(
        db_session, channel="telegram", external_chat_id="no-link", external_user_id=None,
        external_message_id="orphan", text="hello",
    ) == {"state": "unlinked"}

    received = channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="with-file", text="  ", display_name="Customer",
        now=now, received_at=now,
        attachment={"data": b"private", "filename": "../voice.txt", "content_type": "text/plain; charset=utf-8"},
    )
    assert received["state"] == "received"
    message = db_session.get(SupportTicketMessage, uuid.UUID(received["message_id"]))
    ticket = db_session.get(SupportTicket, uuid.UUID(received["ticket_id"]))
    attachment = db_session.scalar(select(SupportTicketAttachment).where(
        SupportTicketAttachment.message_id == message.id,
    ))
    assert ticket.language == "en" and ticket.status == "waiting_on_admin"
    assert message.body == "Attachment received: ../voice.txt"
    assert attachment.filename == "voice.txt" and attachment.content_type == "text/plain"
    assert attachment.sha256 == hashlib.sha256(b"private").hexdigest()
    assert support_store.get(
        organization_id=user.organization_id, owner_user_id=user.id, attachment_id=attachment.id,
    ) == b"private"
    assert link.display_name == "Customer" and link.last_inbound_at == now
    assert channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="with-file", text="duplicate",
    ) == {"state": "duplicate"}
    next_message = channels.ingest_text_message(
        db_session, channel="whatsapp", external_chat_id="inbound-100", external_user_id="100",
        external_message_id="second", text="دنبالهٔ درخواست", now=now + timedelta(seconds=1),
    )
    assert next_message["ticket_id"] == received["ticket_id"]
    assert channels.inbound_message_exists(db_session, channel="whatsapp", external_message_id="second")
    assert channels.has_active_channel_link(db_session, channel="whatsapp", external_chat_id="inbound-100")


def test_outbox_transient_retry_then_success_is_durable(db_session, register_org, monkeypatch):
    _user, link, _ticket, message, row = _outbox(db_session, register_org())
    calls = []

    def temporary_failure(*args, **kwargs):
        calls.append("failed")
        raise channels.ChannelDeliveryError("provider timeout")

    monkeypatch.setattr(channels, "_deliver", temporary_failure)
    first = channels.process_outbox(db_session, limit=1)
    assert first == {"attempted": 1, "sent": 0, "failed": 1, "blocked": 0}
    db_session.refresh(row)
    assert row.status == "pending" and row.attempts == 1 and row.next_attempt_at > datetime.now(timezone.utc)
    assert row.locked_until is None and "provider timeout" in row.last_error

    row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.flush()
    monkeypatch.setattr(channels, "_deliver", lambda *_args, **_kwargs: ["telegram-777"])
    second = channels.process_outbox(db_session, limit=1)
    assert second == {"attempted": 1, "sent": 1, "failed": 0, "blocked": 0}
    db_session.refresh(row)
    db_session.refresh(message)
    db_session.refresh(link)
    assert row.status == "sent" and row.attempts == 2
    assert row.provider_message_ids == ["telegram-777"] and row.last_error is None
    assert message.provider == "telegram" and link.last_outbound_at is not None
    assert channels.process_outbox(db_session, limit=1)["attempted"] == 0
    assert calls == ["failed"]


def test_outbox_blocked_state_and_retry_budget(db_session, register_org, monkeypatch):
    account = register_org()
    _user, revoked_link, _ticket, _message, blocked_row = _outbox(db_session, account, revoked=True)
    _user, _link, _ticket, _message, capped_row = _outbox(
        db_session, account, attempts=channels.OUTBOX_MAX_ATTEMPTS - 1,
    )
    monkeypatch.setattr(channels, "_deliver", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        channels.ChannelDeliveryError("upstream unavailable"),
    ))
    result = channels.process_outbox(db_session, limit=2)
    assert result == {"attempted": 2, "sent": 0, "failed": 1, "blocked": 1}
    db_session.refresh(blocked_row)
    db_session.refresh(capped_row)
    assert blocked_row.status == "blocked" and blocked_row.next_attempt_at is None
    assert capped_row.status == "failed" and capped_row.attempts == channels.OUTBOX_MAX_ATTEMPTS
    assert channels.retry_outbox(db_session, outbox_id=blocked_row.id, admin=_user).status == "pending"
    assert channels.retry_outbox(db_session, outbox_id=capped_row.id, admin=_user).attempts == 0
    assert channels.retry_outbox(db_session, outbox_id=uuid.uuid4(), admin=_user) is None
    status = channels.admin_channel_status(db_session)
    assert {item["channel"] for item in status["providers"]} == {"telegram", "whatsapp"}
    assert status["outbox_counts"]["pending"] >= 2


@pytest.mark.parametrize("case", ["verified_file", "missing_file", "corrupt_file", "too_many_files"])
def test_outbox_revalidates_private_attachment_bytes_before_provider_delivery(
    db_session, register_org, monkeypatch, support_store, case,
):
    import hashlib

    from app.models.support_ticket import SupportTicketAttachment

    user, _link, ticket, message, row = _outbox(db_session, register_org())
    payload = b"verified support evidence"
    attachment_count = 6 if case == "too_many_files" else 1
    descriptors = []
    for index in range(attachment_count):
        attachment_id = uuid.uuid4()
        expected = hashlib.sha256(payload).hexdigest()
        attachment = SupportTicketAttachment(
            id=attachment_id, organization_id=ticket.organization_id, ticket_id=ticket.id,
            message_id=message.id, uploaded_by_user_id=user.id,
            filename="../private\r\nquote.txt", content_type="text/plain; charset=utf-8",
            byte_size=len(payload), sha256=expected,
        )
        db_session.add(attachment)
        descriptors.append(attachment_id)
        if case in ("verified_file", "corrupt_file") and index == 0:
            support_store.put(
                organization_id=ticket.organization_id, owner_user_id=ticket.user_id,
                attachment_id=attachment_id,
                data=payload if case == "verified_file" else b"changed bytes",
            )
    db_session.flush()

    deliveries = []
    monkeypatch.setattr(channels, "_deliver", lambda link, text, now, attachments:
                        deliveries.append((link.channel, text, attachments)) or ["provider-message-1"])
    result = channels.process_outbox(db_session, limit=1)
    db_session.refresh(row)
    if case == "verified_file":
        assert result == {"attempted": 1, "sent": 1, "failed": 0, "blocked": 0}
        assert row.status == "sent"
        assert deliveries[0][2] == [{
            "filename": "privatequote.txt", "content_type": "text/plain", "data": payload,
        }]
    else:
        expected_attempted = 0 if case == "too_many_files" else 1
        assert result == {"attempted": expected_attempted, "sent": 0, "failed": 0, "blocked": 1}
        assert row.status == "blocked" and row.next_attempt_at is None and row.locked_until is None
        assert deliveries == []
        assert row.last_error


def test_unlink_blocks_pending_and_sending_replies(db_session, register_org, channel_settings):
    account = register_org()
    user, link, _ticket, _message, row = _outbox(db_session, account)
    second = SupportChannelOutbox(
        organization_id=row.organization_id, message_id=uuid.uuid4(), link_id=link.id,
        provider="telegram", status="sending", locked_until=datetime.now(timezone.utc) + timedelta(minutes=1),
    )
    # The second row needs a real message because of its composite foreign key.
    second_message = SupportTicketMessage(
        organization_id=row.organization_id, ticket_id=db_session.get(SupportTicket, _ticket.id).id,
        author_kind="platform_admin", source="dashboard", body="Another reply.",
    )
    db_session.add(second_message)
    db_session.flush()
    second.message_id = second_message.id
    db_session.add(second)
    db_session.flush()
    assert channels.unlink(db_session, user, "telegram")
    db_session.refresh(row)
    db_session.refresh(second)
    assert row.status == second.status == "blocked"
    assert row.next_attempt_at is None and second.locked_until is None
    assert not channels.unlink(db_session, user, "telegram")


def test_channel_config_validation_and_safe_url_policy(monkeypatch, channel_settings):
    assert channels.channel_config("telegram")["configured"] is True
    assert channels.channel_config("whatsapp")["configured"] is True
    monkeypatch.setattr(channels.settings, "TELEGRAM_WEBHOOK_SECRET", "bad secret")
    monkeypatch.setattr(channels.settings, "TELEGRAM_BOT_USERNAME", "x")
    assert "TELEGRAM_WEBHOOK_SECRET (invalid)" in channels.channel_config("telegram")["missing"]
    assert "TELEGRAM_BOT_USERNAME (invalid)" in channels.channel_config("telegram")["missing"]
    monkeypatch.setattr(channels.settings, "WHATSAPP_GRAPH_API_VERSION", "latest")
    monkeypatch.setattr(channels.settings, "WHATSAPP_BUSINESS_PHONE", "12")
    missing = channels.channel_config("whatsapp")["missing"]
    assert "WHATSAPP_GRAPH_API_VERSION (invalid)" in missing
    assert "WHATSAPP_BUSINESS_PHONE (invalid)" in missing
    with pytest.raises(ValueError):
        channels.channel_config("sms")

    channels._validate_media_url("https://api.telegram.org/file/a", channel="telegram")
    channels._validate_media_url("https://lookaside.fbsbx.com/a", channel="whatsapp")
    for url, channel in (
        ("http://api.telegram.org/a", "telegram"),
        ("https://api.telegram.org.evil.test/a", "telegram"),
        ("https://user@api.telegram.org/a", "telegram"),
        ("https://graph.facebook.com:444/a", "whatsapp"),
        ("https://127.0.0.1/a", "whatsapp"),
    ):
        with pytest.raises(channels.ChannelDeliveryError) as rejected:
            channels._validate_media_url(url, channel=channel)
        assert rejected.value.blocked


def test_reported_hash_forms_and_link_token_expiry_are_checked(db_session, register_org, channel_settings):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    old = channels.SupportChannelLinkToken(
        organization_id=user.organization_id, user_id=user.id, channel="telegram",
        token_hash=hashlib.sha256(b"expired-link").hexdigest(),
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    recent_consumed = channels.SupportChannelLinkToken(
        organization_id=user.organization_id, user_id=user.id, channel="whatsapp",
        token_hash=hashlib.sha256(b"old-consumed").hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        consumed_at=datetime.now(timezone.utc) - timedelta(days=31),
    )
    db_session.add_all([old, recent_consumed])
    db_session.flush()
    assert channels.consume_link_token(
        db_session, channel="telegram", raw_token="expired-link", external_chat_id="1",
        external_user_id="1", display_name=None,
    ) is None
    assert channels._media_hash_matches(hashlib.sha256(b"payload").hexdigest(), b"payload")
    assert channels._media_hash_matches(hashlib.sha256(b"payload").digest().hex(), b"payload")
    assert not channels._media_hash_matches("different", b"payload")
    assert channels.purge_expired_link_tokens(db_session) == 2
    assert db_session.get(type(old), old.id) is None


class _Response:
    def __init__(self, data: bytes, *, url: str, content_type: str = "application/json", content_length=None):
        self.data = data
        self.url = url
        self.closed = False
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)

    def read(self, limit):
        return self.data[:limit]

    def geturl(self):
        return self.url

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class _Opener:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _http_error(code: int, *, location: str | None = None):
    headers = Message()
    if location:
        headers["Location"] = location
    return HTTPError("https://api.telegram.org/file/a", code, "provider", headers, BytesIO())


def test_provider_media_download_follows_only_validated_redirects(monkeypatch):
    body = b"provider media bytes"
    response = _Response(body, url="https://api.telegram.org/file/b", content_type="text/plain")
    opener = _Opener(_http_error(302, location="/file/b"), response)
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_args: opener)
    assert channels._download_provider_bytes("https://api.telegram.org/file/a", channel="telegram") == (
        body, "text/plain",
    )
    assert len(opener.requests) == 2
    assert opener.requests[0][0].get_method() == "GET"
    assert opener.requests[0][1] == 15
    assert response.closed

    unsafe = _Opener(_http_error(302, location="https://127.0.0.1/admin"))
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_args: unsafe)
    with pytest.raises(channels.ChannelDeliveryError, match="untrusted") as rejected:
        channels._download_provider_bytes("https://api.telegram.org/file/a", channel="telegram")
    assert rejected.value.blocked and len(unsafe.requests) == 1


@pytest.mark.parametrize("outcome,expected,blocked", [
    (_http_error(429), "HTTP 429", False),
    (_http_error(503), "HTTP 503", False),
    (_http_error(404), "HTTP 404", True),
    (_Response(b"", url="https://api.telegram.org/file/a"), "empty attachment", True),
    (_Response(b"12345", url="https://api.telegram.org/file/a", content_length=99), "5 MiB limit", True),
])
def test_provider_media_download_rejects_bad_responses(monkeypatch, outcome, expected, blocked):
    opener = _Opener(outcome)
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_args: opener)
    with pytest.raises(channels.ChannelDeliveryError, match=expected) as rejected:
        channels._download_provider_bytes(
            "https://api.telegram.org/file/a", channel="telegram", max_bytes=4,
        )
    assert rejected.value.blocked is blocked


def test_provider_json_transport_validates_json_size_and_http_classification(monkeypatch):
    response = _Response(b'{"ok":true}', url="https://provider.test/send")
    opener = _Opener(response)
    monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_args: opener)
    result = channels._request_json("https://provider.test/send", {"text": "سلام"}, {"X-Test": "yes"})
    assert result == {"ok": True}
    request, timeout = opener.requests[0]
    assert json.loads(request.data.decode()) == {"text": "سلام"}
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("X-test") == "yes" and timeout == 12

    for data in (b"not json", b"[]"):
        opener = _Opener(_Response(data, url="https://provider.test/send"))
        monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_args, opener=opener: opener)
        with pytest.raises(channels.ChannelDeliveryError) as rejected:
            channels._request_json("https://provider.test/send", {})
        assert rejected.value.blocked

    for code, blocked in ((401, True), (429, False), (503, False)):
        opener = _Opener(_http_error(code))
        monkeypatch.setattr(channels.urllib.request, "build_opener", lambda *_args, opener=opener: opener)
        with pytest.raises(channels.ChannelDeliveryError, match=f"HTTP {code}") as rejected:
            channels._request_json("https://provider.test/send", {})
        assert rejected.value.blocked is blocked


def test_multipart_delivery_and_channel_payloads_are_sanitized(monkeypatch, channel_settings):
    body, media_type = channels._multipart_body(
        {"chat_id": "42"}, file_field="document", filename="../résumé\n.txt",
        content_type="text/plain; charset=utf-8", data=b"payload",
    )
    assert media_type.startswith("multipart/form-data; boundary=aiol-")
    assert b'filename="rsum.txt"' in body
    assert b"filename*=UTF-8''%2F" not in body  # parent path is discarded before encoding
    assert b"filename*=UTF-8''r%C3%A9sum%C3%A9.txt" in body
    assert b"Content-Type: text/plain\r\n" in body and body.endswith(b"payload\r\n--" + media_type.split("boundary=")[1].encode() + b"--\r\n")
    with pytest.raises(channels.ChannelDeliveryError) as rejected:
        channels._multipart_body({"field": "bad\nvalue"}, file_field="document", filename="x",
                                 content_type="text/plain", data=b"x")
    assert rejected.value.blocked

    calls = []
    def provider_reply(url, payload, headers=None):
        calls.append((url, payload, headers))
        return ({"ok": True, "result": {"message_id": 17}} if "api.telegram.org" in url
                else {"messages": [{"id": "wa-17"}]})

    monkeypatch.setattr(channels, "_request_json", provider_reply)
    assert channels._telegram_send("chat-1", "hello") == "17"
    assert calls[-1][1] == {"chat_id": "chat-1", "text": "hello", "disable_web_page_preview": True}
    link = SimpleNamespace(external_chat_id="15551234567", last_inbound_at=datetime.now(timezone.utc))
    assert channels._whatsapp_send(link, "hello", datetime.now(timezone.utc)) == "wa-17"
    assert calls[-1][1]["type"] == "text" and calls[-1][1]["text"]["preview_url"] is False
    assert calls[-1][2] == {"Authorization": "Bearer fixture-access"}


def test_outbound_delivery_chunks_text_and_applies_provider_media_rules(monkeypatch, channel_settings):
    now = datetime.now(timezone.utc)
    telegram = SimpleNamespace(channel="telegram", external_chat_id="tg-1")
    sent_text, sent_files = [], []
    monkeypatch.setattr(channels, "_telegram_send", lambda chat, text: sent_text.append((chat, text)) or str(len(sent_text)))
    monkeypatch.setattr(channels, "_telegram_send_document", lambda chat, item: sent_files.append((chat, item)) or "file-id")
    attachments = [{"filename": "evidence.txt", "content_type": "text/plain", "data": b"data"}]
    text = "a" * 3501
    ids = channels._deliver(telegram, text, now, attachments)
    assert ids == ["1", "2", "file-id"] and "".join(piece for _, piece in sent_text) == text
    assert len(sent_text[0][1]) == 3500 and sent_files[0][1] == attachments[0]
    with pytest.raises(channels.ChannelDeliveryError) as rejected:
        channels._deliver(telegram, "  ", now)
    assert rejected.value.blocked

    whatsapp = SimpleNamespace(
        channel="whatsapp", external_chat_id="15550001111", last_inbound_at=now - timedelta(hours=1),
    )
    media_calls, text_calls = [], []
    monkeypatch.setattr(channels, "_whatsapp_send_media", lambda link, item, at, caption=None:
                        media_calls.append((item, caption)) or "media-id")
    monkeypatch.setattr(channels, "_whatsapp_send", lambda link, text, at: text_calls.append(text) or "text-id")
    image = {"filename": "photo.png", "content_type": "image/png", "data": b"image"}
    assert channels._deliver(whatsapp, "caption", now, [image]) == ["media-id"]
    assert media_calls[-1] == (image, "caption") and text_calls == []
    audio = {"filename": "voice.ogg", "content_type": "audio/ogg", "data": b"audio"}
    assert channels._deliver(whatsapp, "transcript", now, [audio]) == ["text-id", "media-id"]
    assert text_calls == ["transcript"] and media_calls[-1] == (audio, None)
    assert channels._deliver(whatsapp, "x" * 901, now, [image]) == ["text-id", "media-id"]
    assert text_calls[-1] == "x" * 901 and media_calls[-1] == (image, None)

    expired = SimpleNamespace(**{**vars(whatsapp), "last_inbound_at": now - timedelta(hours=25)})
    with pytest.raises(channels.ChannelDeliveryError, match="24-hour") as rejected:
        channels._deliver(expired, "caption", now, [image])
    assert rejected.value.blocked


def test_whatsapp_out_of_window_delivery_requires_and_uses_a_safe_template(monkeypatch, channel_settings):
    now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
    link = SimpleNamespace(
        channel="whatsapp", external_chat_id="15550001111",
        last_inbound_at=now - timedelta(hours=25),
    )
    calls = []
    monkeypatch.setattr(channels, "_request_json", lambda url, payload, headers=None:
                        calls.append((url, payload, headers)) or {"messages": [{"id": "wamid.template-1"}]})
    monkeypatch.setattr(channels.settings, "WHATSAPP_SUPPORT_TEMPLATE_NAME", "", raising=False)
    with pytest.raises(channels.ChannelDeliveryError, match="24-hour customer-service window has expired") as missing:
        channels._whatsapp_send(link, "Support update", now)
    assert missing.value.blocked and calls == []

    monkeypatch.setattr(channels.settings, "WHATSAPP_SUPPORT_TEMPLATE_NAME", "unsafe-template!", raising=False)
    with pytest.raises(channels.ChannelDeliveryError, match="template name is invalid") as invalid:
        channels._whatsapp_send(link, "Support update", now)
    assert invalid.value.blocked and calls == []

    monkeypatch.setattr(channels.settings, "WHATSAPP_SUPPORT_TEMPLATE_NAME", "support_update", raising=False)
    monkeypatch.setattr(channels.settings, "WHATSAPP_SUPPORT_TEMPLATE_LANGUAGE", "fa", raising=False)
    assert channels._whatsapp_send(link, "Support update", now) == "wamid.template-1"
    url, payload, headers = calls[0]
    assert url.endswith("/v27.0/1234567890/messages")
    assert headers == {"Authorization": "Bearer fixture-access"}
    assert payload["type"] == "template" and payload["template"]["name"] == "support_update"
    assert payload["template"]["language"] == {"code": "fa"}
    assert payload["template"]["components"][0]["parameters"][0]["text"] == "Support update"


def test_discard_inbound_attachment_removes_only_the_staged_owner_file(monkeypatch, tmp_path):
    import app.services.support_attachment_storage as storage

    store = SupportAttachmentStore(tmp_path / "private-inbound")
    monkeypatch.setattr(storage, "_store", store)
    organization_id, owner_user_id, attachment_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    store.put(
        organization_id=organization_id, owner_user_id=owner_user_id,
        attachment_id=attachment_id, data=b"staged inbound bytes",
    )
    cleanup = {
        "organization_id": str(organization_id), "owner_user_id": str(owner_user_id),
        "attachment_id": str(attachment_id),
    }
    channels.discard_inbound_attachment(cleanup)
    with pytest.raises(FileNotFoundError):
        store.get(organization_id=organization_id, owner_user_id=owner_user_id, attachment_id=attachment_id)
    channels.discard_inbound_attachment(None)
    channels.discard_inbound_attachment({"organization_id": "malformed"})


def test_one_off_channel_notices_and_expired_pairing_token_cleanup(db_session, register_org, monkeypatch):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    now = datetime.now(timezone.utc)
    expired = SupportChannelLinkToken(
        organization_id=user.organization_id, user_id=user.id, channel="telegram",
        token_hash=hashlib.sha256(b"expired-token").hexdigest(), expires_at=now - timedelta(seconds=1),
    )
    old_consumed = SupportChannelLinkToken(
        organization_id=user.organization_id, user_id=user.id, channel="whatsapp",
        token_hash=hashlib.sha256(b"old-consumed-token").hexdigest(), expires_at=now + timedelta(days=1),
        consumed_at=now - timedelta(days=31),
    )
    recent_consumed = SupportChannelLinkToken(
        organization_id=user.organization_id, user_id=user.id, channel="telegram",
        token_hash=hashlib.sha256(b"recent-consumed-token").hexdigest(), expires_at=now + timedelta(days=1),
        consumed_at=now - timedelta(days=29),
    )
    active = SupportChannelLinkToken(
        organization_id=user.organization_id, user_id=user.id, channel="whatsapp",
        token_hash=hashlib.sha256(b"active-token").hexdigest(), expires_at=now + timedelta(days=1),
    )
    db_session.add_all([expired, old_consumed, recent_consumed, active])
    db_session.flush()

    sends = []
    monkeypatch.setattr(channels, "_telegram_send", lambda chat_id, text: sends.append(("telegram", chat_id, text)))
    monkeypatch.setattr(channels, "_whatsapp_send", lambda link, text, at:
                        sends.append((link.channel, link.external_chat_id, text, link.last_inbound_at, at)))
    channels.send_telegram_notice("tg-123", "Please retry linking.")
    channels.send_whatsapp_notice("wa-123", "Please retry linking.", now)
    assert sends[0] == ("telegram", "tg-123", "Please retry linking.")
    assert sends[1] == ("whatsapp", "wa-123", "Please retry linking.", now, now)

    assert channels.purge_expired_link_tokens(db_session) == 2
    remaining = db_session.scalars(select(SupportChannelLinkToken).where(
        SupportChannelLinkToken.organization_id == user.organization_id,
    )).all()
    assert {row.id for row in remaining} == {recent_consumed.id, active.id}


def test_inbound_attachment_storage_failure_propagates(
    db_session, register_org, support_store, monkeypatch,
):
    account = register_org()
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    link = SupportChannelLink(
        organization_id=user.organization_id, user_id=user.id, channel="whatsapp",
        external_chat_id="inbound-err", linked_at=now,
    )
    db_session.add(link)
    db_session.flush()

    monkeypatch.setattr(
        support_store,
        "restore_transactionally",
        lambda **kwargs: (_ for _ in ()).throw(OSError("storage down")),
    )
    with pytest.raises(OSError):
        channels.ingest_text_message(
            db_session, channel="whatsapp", external_chat_id="inbound-err",
            external_user_id="100", external_message_id="with-file-err",
            text="", display_name="Customer", now=now, received_at=now,
            attachment={
                "data": b"private",
                "filename": "a.txt",
                "content_type": "text/plain",
            },
        )