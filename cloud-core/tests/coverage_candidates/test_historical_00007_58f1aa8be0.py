"""Regression tests for signed WhatsApp support callbacks and shared provider failures."""

import hashlib
import hmac
import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.support_channel import SupportChannelLink
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.services import support_attachment_storage as storage
from app.services import support_channel_service as channels


SENDER = "12025550123"
UNKNOWN = "12025550124"
PHONE_ID = "pytest-phone-id"
WA_SECRET = "pytest-whatsapp-signing-key"
TG_SECRET = "t" * 32
WA_PATH = "/api/v1/support/webhooks/whatsapp"
TG_PATH = "/api/v1/support/webhooks/telegram"
ACK = {"whatsapp": {"accepted": 1}, "telegram": {"ok": True}}
PROVIDER_LABEL = {"whatsapp": "WhatsApp", "telegram": "Telegram"}
MEDIA_EXTERNAL_ID = {"whatsapp": "wamid.regression.media", "telegram": f"{SENDER}:17"}


@pytest.fixture(autouse=True)
def provider_config(monkeypatch):
    settings = {
        "PUBLIC_BASE_URL": "https://support.example.test",
        "API_V1_PREFIX": "/api/v1",
        "WHATSAPP_APP_SECRET": WA_SECRET,
        "WHATSAPP_ACCESS_TOKEN": "pytest-access-token",
        "WHATSAPP_VERIFY_TOKEN": "v" * 32,
        "WHATSAPP_PHONE_NUMBER_ID": PHONE_ID,
        "WHATSAPP_BUSINESS_PHONE": "12025550100",
        "WHATSAPP_GRAPH_API_VERSION": "v27.0",
        "TELEGRAM_BOT_TOKEN": "pytest-bot-token",
        "TELEGRAM_BOT_USERNAME": "pytest_support_bot",
        "TELEGRAM_WEBHOOK_SECRET": TG_SECRET,
    }
    for key, value in settings.items():
        monkeypatch.setattr(channels.settings, key, value)

    def unexpected_download(message):
        pytest.fail(f"Unexpected provider download for {message!r}")

    monkeypatch.setattr(channels, "download_whatsapp_media", unexpected_download)
    monkeypatch.setattr(channels, "download_telegram_media", unexpected_download)


@pytest.fixture(autouse=True)
def notices(monkeypatch):
    sent = []

    def whatsapp(recipient, text, *, now=None):
        sent.append(("whatsapp", recipient, text, now))

    def telegram(recipient, text):
        sent.append(("telegram", recipient, text, None))

    monkeypatch.setattr(channels, "send_whatsapp_notice", whatsapp)
    monkeypatch.setattr(channels, "send_telegram_notice", telegram)
    return sent


@pytest.fixture
def linked_account(db_session, register_org):
    def create(provider):
        account = register_org()
        link = SupportChannelLink(
            organization_id=UUID(account["organization"]["id"]),
            user_id=UUID(account["user"]["id"]),
            channel=provider,
            external_chat_id=SENDER,
            external_user_id=SENDER,
            linked_at=datetime.now(timezone.utc),
        )
        db_session.add(link)
        db_session.commit()
        return link

    return create


@pytest.fixture
def attachment_root(monkeypatch, tmp_path):
    root = tmp_path / "private-support"
    monkeypatch.setattr(storage, "_store", storage.SupportAttachmentStore(root=root))
    return root


def _whatsapp_body(client, body, *, signature=None):
    if signature is None:
        signature = "sha256=" + hmac.new(WA_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post(WA_PATH, content=body, headers={"X-Hub-Signature-256": signature})


def _signed(client, payload):
    return _whatsapp_body(client, json.dumps(payload).encode())


def _value(messages, *, phone_id=PHONE_ID):
    return {
        "metadata": {"phone_number_id": phone_id},
        "contacts": [None, {}, {"wa_id": SENDER, "profile": {"name": "Callback Customer"}}],
        "messages": messages,
    }


def _payload(*messages):
    return {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"value": _value(list(messages))}]}],
    }


def _text(message_id, body, *, sender=SENDER):
    return {"from": sender, "id": message_id, "type": "text", "text": {"body": body}}


def _media(client, provider):
    if provider == "whatsapp":
        return _signed(client, _payload({
            "from": SENDER,
            "id": MEDIA_EXTERNAL_ID[provider],
            "type": "document",
            "document": {"id": "fixture-file"},
        }))
    message = {
        "message_id": 17,
        "chat": {"id": int(SENDER), "type": "private"},
        "document": {"file_id": "fixture-file", "file_name": "fixture.txt"},
    }
    return client.post(TG_PATH, json={"message": message}, headers={"X-Telegram-Bot-Api-Secret-Token": TG_SECRET})


def _messages(db, provider, external_id=None):
    query = select(SupportTicketMessage).where(SupportTicketMessage.provider == provider)
    if external_id is not None:
        query = query.where(SupportTicketMessage.external_message_id == external_id)
    return db.scalars(query).all()


def _assert_ack(response, expected):
    assert response.status_code == 200, response.text
    assert response.json() == expected


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["error"] == {"code": code, "message": message}
    assert body["request_id"]


def _assert_notice(notice, provider, recipient, fragment):
    actual_provider, actual_recipient, text, _ = notice
    assert (actual_provider, actual_recipient) == (provider, recipient)
    english, persian = text.split("\n", 1)
    assert fragment in english
    assert persian.strip()


def _contains_attachment(root, data):
    return any(path.read_bytes() == data for path in root.rglob("*") if path.is_file())


def test_telegram_configuration_and_update_validation(client, monkeypatch, notices):
    headers = {"X-Telegram-Bot-Api-Secret-Token": TG_SECRET}
    with monkeypatch.context() as patch:
        patch.setattr(channels.settings, "TELEGRAM_BOT_TOKEN", None)
        _assert_error(client.post(TG_PATH, json={}, headers=headers), 503, "HTTP_ERROR", "Telegram support is not configured.")
    _assert_error(client.post(TG_PATH, json={}), 401, "UNAUTHORIZED", "Invalid Telegram webhook secret.")
    for body in (b"{", b"[]"):
        _assert_error(client.post(TG_PATH, content=body, headers=headers), 400, "BAD_REQUEST", "Invalid Telegram update.")
    _assert_ack(client.post(TG_PATH, json={"message": []}, headers=headers), ACK["telegram"])
    assert notices == []


def test_whatsapp_validates_signature_before_parsing(client, monkeypatch, notices):
    with monkeypatch.context() as patch:
        patch.setattr(channels.settings, "WHATSAPP_ACCESS_TOKEN", None)
        _assert_error(_whatsapp_body(client, b"{}"), 503, "HTTP_ERROR", "WhatsApp support is not configured.")
    malformed = b"{"
    _assert_error(_whatsapp_body(client, malformed, signature="sha256=" + "0" * 64), 401, "UNAUTHORIZED", "Invalid WhatsApp webhook signature.")
    for body in (malformed, b"\xff"):
        _assert_error(_whatsapp_body(client, body), 400, "BAD_REQUEST", "Invalid WhatsApp webhook payload.")
    for ignored in ([], {"object": "other"}):
        _assert_ack(_signed(client, ignored), {"accepted": 0})
    assert notices == []


def test_whatsapp_filters_batch_and_deduplicates_valid_message(client, db_session, linked_account, notices):
    link = linked_account("whatsapp")
    event_at = datetime.fromtimestamp(1700000000, timezone.utc)
    valid = dict(_text("wamid.valid", "Check this invoice."), timestamp="1700000000")
    linked_location = {"from": SENDER, "id": "wamid.location.linked", "type": "location", "timestamp": "1700000001"}
    unknown_location = {**linked_location, "from": UNKNOWN, "id": "wamid.location.unknown"}
    unknown_media = {"from": UNKNOWN, "id": "wamid.unlinked.media", "type": "image", "image": {"id": "do-not-fetch"}}
    payload = {
        "object": "whatsapp_business_account",
        "entry": [None, {"changes": [
            42,
            {"value": _value([_text("wamid.wrong.phone", "Wrong phone")], phone_id="other")},
            {"value": _value([
                [], _text("wamid.no.sender", "Missing sender", sender=""),
                _text("", "Missing ID"), valid, linked_location, unknown_location, unknown_media,
            ])},
        ]}],
    }
    _assert_ack(_signed(client, payload), {"accepted": 4})
    _assert_ack(_signed(client, _payload(valid)), ACK["whatsapp"])
    row, = _messages(db_session, "whatsapp")
    assert (row.external_message_id, row.body, row.created_at) == ("wamid.valid", "Check this invoice.", event_at)
    assert (row.organization_id, row.author_user_id) == (link.organization_id, link.user_id)
    db_session.refresh(link)
    assert link.display_name == "Callback Customer"
    assert link.last_inbound_at == datetime.fromtimestamp(1700000001, timezone.utc)
    unsupported, pairing_hint = notices
    _assert_notice(unsupported, "whatsapp", SENDER, "message type isn't supported")
    _assert_notice(pairing_hint, "whatsapp", UNKNOWN, "create a fresh link")
    assert unsupported[3] == link.last_inbound_at


@pytest.mark.parametrize("integrity_failure", [False, True], ids=["created", "integrity-retry"])
def test_whatsapp_pairing_persists_once(client, db_session, register_org, monkeypatch, notices, integrity_failure):
    account = register_org()
    owner = UUID(account["user"]["id"])
    org = UUID(account["organization"]["id"])
    created = client.post("/api/v1/support/channels/whatsapp/link", headers=account["headers"])
    assert created.status_code == 201, created.text
    connect, = parse_qs(urlsplit(created.json()["link_url"]).query)["text"]
    payload = _payload(_text("wamid.connect", connect))
    query = select(SupportChannelLink).where(SupportChannelLink.channel == "whatsapp", SupportChannelLink.user_id == owner)
    _assert_ack(_signed(client, _payload(_text("wamid.invalid.token", "AIOL CONNECT invalid-token"))), ACK["whatsapp"])
    _assert_notice(notices.pop(), "whatsapp", SENDER, "create a fresh link")
    assert db_session.scalars(query).all() == []

    if integrity_failure:
        def fail_pairing_audit(db, **kwargs):
            assert kwargs["action"] == "support_channel.linked"
            assert db.scalar(query).external_chat_id == SENDER
            raise IntegrityError("pairing insert", {}, RuntimeError("simulated constraint conflict"))

        with monkeypatch.context() as patch:
            patch.setattr(channels, "record_audit_log", fail_pairing_audit)
            _assert_ack(_signed(client, payload), ACK["whatsapp"])
        assert db_session.scalars(query).all() == []
        _assert_notice(notices.pop(), "whatsapp", SENDER, "create a fresh link")

    for _ in range(2):
        _assert_ack(_signed(client, payload), ACK["whatsapp"])
    link, = db_session.scalars(query).all()
    assert (link.organization_id, link.external_chat_id, link.external_user_id, link.display_name) == (org, SENDER, SENDER, "Callback Customer")
    connected, = notices
    _assert_notice(connected, "whatsapp", SENDER, "support account is connected")
    assert _messages(db_session, "whatsapp") == []


def test_whatsapp_notifies_unlinked_and_oversized_text(client, db_session, linked_account, notices):
    linked_account("whatsapp")
    _assert_ack(_signed(client, _payload(
        _text("wamid.unlinked.text", "Please help", sender=UNKNOWN),
        _text("wamid.too.long", "a" * 8001),
    )), {"accepted": 2})
    pairing_hint, too_long = notices
    _assert_notice(pairing_hint, "whatsapp", UNKNOWN, "create a fresh link")
    _assert_notice(too_long, "whatsapp", SENDER, "under 8,000 characters")
    assert _messages(db_session, "whatsapp") == []


@pytest.mark.parametrize("provider", ["telegram", "whatsapp"])
def test_media_rejections_and_provider_retry(client, db_session, linked_account, monkeypatch, notices, provider):
    link = linked_account(provider)
    download_name = f"download_{provider}_media"

    def blocked(message):
        raise channels.ChannelDeliveryError("provider refused file", blocked=True)

    def transient(message):
        raise channels.ChannelDeliveryError("provider timed out")

    monkeypatch.setattr(channels, download_name, blocked)
    _assert_ack(_media(client, provider), ACK[provider])
    blocked_notice, = notices
    _assert_notice(blocked_notice, provider, SENDER, "Files must be 5 MiB or smaller")
    db_session.refresh(link)
    activity = link.last_inbound_at
    assert activity is not None

    monkeypatch.setattr(channels, download_name, transient)
    _assert_error(
        _media(client, provider), 503, "HTTP_ERROR",
        f"{PROVIDER_LABEL[provider]} media download is temporarily unavailable; retry the webhook.",
    )
    db_session.refresh(link)
    assert link.last_inbound_at == activity
    assert notices == [blocked_notice]
    assert _messages(db_session, provider) == []


@pytest.mark.parametrize("invalid_bytes", [True, False], ids=["empty", "over-limit"])
def test_whatsapp_rejects_invalid_downloaded_attachment(client, db_session, linked_account, monkeypatch, notices, invalid_bytes):
    linked_account("whatsapp")
    data = b"" if invalid_bytes else b"a" * (channels.MAX_SUPPORT_ATTACHMENT_BYTES + 1)
    monkeypatch.setattr(channels, "download_whatsapp_media", lambda message: {"data": data})
    _assert_ack(_media(client, "whatsapp"), ACK["whatsapp"])
    rejected, = notices
    _assert_notice(rejected, "whatsapp", SENDER, "Files must be 5 MiB or smaller")
    assert _messages(db_session, "whatsapp") == []


@pytest.mark.parametrize(("provider", "failure"), [
    pytest.param("telegram", "delivery", id="delivery-telegram"),
    pytest.param("whatsapp", "delivery", id="delivery-whatsapp"),
    pytest.param("whatsapp", "integrity", id="integrity-whatsapp"),
    pytest.param("whatsapp", "unexpected", id="unexpected-whatsapp"),
])
def test_attachment_transaction_rolls_back(
    client, db_session, linked_account, monkeypatch, attachment_root, notices, provider, failure,
):
    link = linked_account(provider)
    owner = link.user_id
    organization = link.organization_id
    external_id = MEDIA_EXTERNAL_ID[provider]
    data = b"test attachment contents"
    digest = hashlib.sha256(data).hexdigest()
    download_name = f"download_{provider}_media"
    monkeypatch.setattr(channels, download_name, lambda message: {
        "data": data, "filename": "fixture.txt", "content_type": "text/plain",
    })
    attachments = select(SupportTicketAttachment).where(SupportTicketAttachment.organization_id == organization)
    tickets = select(SupportTicket).where(SupportTicket.organization_id == organization, SupportTicket.user_id == owner)
    attempted = []

    def fail_after_attachment_flush(db, **kwargs):
        assert kwargs["action"] == "support_channel.message_received"
        message, = _messages(db, provider, external_id)
        attachment, = db.scalars(attachments).all()
        assert attachment.message_id == message.id
        assert attachment.sha256 == digest
        assert _contains_attachment(attachment_root, data)
        attempted.append(attachment.id)
        if failure == "delivery":
            raise channels.ChannelDeliveryError("simulated downstream delivery failure")
        if failure == "integrity":
            raise IntegrityError("message insert", {}, RuntimeError("simulated constraint conflict"))
        raise RuntimeError("simulated unexpected persistence failure")

    with monkeypatch.context() as patch:
        patch.setattr(channels, "record_audit_log", fail_after_attachment_flush)
        if failure == "unexpected":
            quiet_client = TestClient(client.app, raise_server_exceptions=False)
            try:
                response = _media(quiet_client, provider)
            finally:
                quiet_client.close()
        else:
            response = _media(client, provider)
    if failure == "delivery":
        _assert_error(response, 503, "HTTP_ERROR", "Private support attachment storage is temporarily unavailable; retry the webhook.")
    elif failure == "integrity":
        _assert_ack(response, ACK[provider])
    else:
        _assert_error(response, 500, "INTERNAL_ERROR", "An unexpected error occurred")
    assert len(attempted) == 1
    assert _messages(db_session, provider, external_id) == []
    assert db_session.scalars(attachments).all() == []
    assert db_session.scalars(tickets).all() == []
    db_session.refresh(link)
    assert link.last_inbound_at is None
    assert not _contains_attachment(attachment_root, data)
    assert notices == []

    _assert_ack(_media(client, provider), ACK[provider])
    message, = _messages(db_session, provider, external_id)
    saved, = db_session.scalars(attachments).all()
    assert (saved.message_id, saved.filename, saved.byte_size) == (message.id, "fixture.txt", len(data))
    assert saved.sha256 == digest
    assert _contains_attachment(attachment_root, data)
    with monkeypatch.context() as patch:
        patch.setattr(channels, download_name, lambda message: pytest.fail("Duplicate media was downloaded"))
        _assert_ack(_media(client, provider), ACK[provider])
    assert [row.id for row in _messages(db_session, provider, external_id)] == [message.id]
    assert [row.id for row in db_session.scalars(attachments).all()] == [saved.id]
