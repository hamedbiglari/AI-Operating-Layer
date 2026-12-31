import hashlib
import hmac
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from app.models.user import User
from app.services import support_channel_service as channels


@pytest.fixture
def configured(monkeypatch):
    for key, value in {
        "PUBLIC_BASE_URL": "https://example.org",
        "TELEGRAM_BOT_USERNAME": "@example_bot",
        "TELEGRAM_WEBHOOK_SECRET": "a" * 32,
        "TELEGRAM_BOT_TOKEN": "fixture",
        "WHATSAPP_APP_SECRET": "fixture",
        "WHATSAPP_PHONE_NUMBER_ID": "12345",
        "WHATSAPP_VERIFY_TOKEN": "fixture",
        "WHATSAPP_ACCESS_TOKEN": "fixture",
        "WHATSAPP_BUSINESS_PHONE": "+1 202 555 0100",
        "WHATSAPP_GRAPH_API_VERSION": "v27.0",
    }.items():
        monkeypatch.setattr(channels.settings, key, value)


@pytest.mark.parametrize("channel", ["telegram", "whatsapp"])
def test_pair_retry_and_unlink_preserve_the_original_owner(configured, db_session, register_org, channel):
    owner, other = [db_session.get(User, UUID(register_org()["user"]["id"])) for _ in range(2)]

    def issue(user):
        url = urlsplit(channels.create_link(db_session, user, channel)["link_url"])
        params = parse_qs(url.query)
        return params["start"][0] if channel == "telegram" else params["text"][0].split()[-1]

    def pair(token, chat="12345678"):
        return channels.consume_link_token(db_session, channel=channel, raw_token=token,
                                           external_chat_id=chat, external_user_id=chat, display_name="Test")

    previous, current = issue(owner), issue(owner)
    assert pair(previous) is None
    link, created = pair(current)
    assert created and link.user_id == owner.id and link.organization_id == owner.organization_id
    db_session.commit()
    assert pair(current) == (link, False)
    assert pair(current, "other") is None
    assert pair(issue(other)) is None
    with pytest.raises(channels.ChannelPairingError):
        issue(owner)
    items = channels.list_user_channels(db_session, owner)["items"]
    assert [x["account_hint"] for x in items if x["linked"]] == ["••••5678"]
    assert not any(x["linked"] for x in channels.list_user_channels(db_session, other)["items"])

    def receive(message_id):
        return channels.ingest_text_message(
            db_session, channel=channel, external_chat_id="12345678", external_user_id="12345678",
            external_message_id=message_id, text="درخواست پشتیبانی",
        )

    message = receive("m1")
    assert message["state"] == "received" and message["user_id"] == str(owner.id)
    db_session.commit()
    assert receive("m1")["state"] == "duplicate"
    assert not channels.unlink(db_session, other, channel)
    assert channels.unlink(db_session, owner, channel)
    assert pair(current) is None
    assert receive("m2")["state"] == "unlinked"
    assert not channels.unlink(db_session, owner, channel)


def test_inbound_signature_and_destination(configured):
    body = b'{"event":1}'
    signature = "sha256=" + hmac.new(b"fixture", body, hashlib.sha256).hexdigest()
    assert channels.verify_whatsapp_signature(body, signature)
    assert not channels.verify_whatsapp_signature(body + b" ", signature)
    assert not channels.verify_whatsapp_signature(body, None)
    assert channels.whatsapp_phone_is_configured({"metadata": {"phone_number_id": "12345"}})
    assert not channels.whatsapp_phone_is_configured({"metadata": {"phone_number_id": "54321"}})
    assert channels.verify_telegram_secret("a" * 32)
    assert not channels.verify_telegram_secret(None)
    assert channels.telegram_identity({"chat": {"type": "group", "id": 1}}) is None
    assert channels.telegram_identity({"chat": {"type": "private", "id": 1}}) == ("1", "1", None)
