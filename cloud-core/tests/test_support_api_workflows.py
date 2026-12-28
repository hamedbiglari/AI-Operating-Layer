"""API workflows for customer support tickets and external provider callbacks."""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from pydantic import SecretStr
from sqlalchemy import select

from app.models.platform_admin import PlatformAdmin
from app.models.support_channel import SupportChannelLink, SupportChannelOutbox
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.services import support_channel_service as channels


def _admin(db, account):
    row = PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    )
    db.add(row)
    db.flush()


def _provider_config(monkeypatch):
    for key, value in {
        "PUBLIC_BASE_URL": "https://support.example",
        "API_V1_PREFIX": "/api/v1",
        "TELEGRAM_BOT_USERNAME": "aiol_support_bot",
        "TELEGRAM_BOT_TOKEN": "telegram-token",
        "TELEGRAM_WEBHOOK_SECRET": "t" * 32,
        "WHATSAPP_APP_SECRET": "whatsapp-secret",
        "WHATSAPP_ACCESS_TOKEN": "whatsapp-token",
        "WHATSAPP_VERIFY_TOKEN": "verify-123",
        "WHATSAPP_PHONE_NUMBER_ID": "phone-123",
        "WHATSAPP_BUSINESS_PHONE": "+1 202 555 0100",
        "WHATSAPP_GRAPH_API_VERSION": "v27.0",
    }.items():
        monkeypatch.setattr(channels.settings, key, value)


def _paired_link(db, account, channel, chat_id):
    user = db.get(User, uuid.UUID(account["user"]["id"]))
    row = SupportChannelLink(
        organization_id=user.organization_id, user_id=user.id, channel=channel,
        external_chat_id=chat_id, external_user_id=chat_id, display_name="Customer",
        linked_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row


def test_ticket_owner_admin_and_inbound_email_lifecycle(client, db_session, register_org, monkeypatch):
    import app.api.v1.support as support

    owner, other, platform = register_org(), register_org(), register_org()
    _admin(db_session, platform)
    monkeypatch.setattr(support, "_kick_email_outbox", lambda: None)
    monkeypatch.setattr(support, "_kick_channel_outbox", lambda: None)
    monkeypatch.setattr(support, "_kick_support_dialogue", lambda *_: None)
    monkeypatch.setattr(support.settings, "INBOUND_EMAIL_WEBHOOK_SECRET", SecretStr("mail-secret"))
    monkeypatch.setattr(support.settings, "SUPPORT_EMAIL", "support@example.dev")

    created = client.post("/api/v1/support/tickets", headers=owner["headers"], json={
        "subject": "  Help with import  ", "category": "technical", "priority": "normal",
        "language": "en", "message": "Import fails for my account.",
    })
    assert created.status_code == 201, created.text
    ticket = created.json()
    assert ticket["subject"] == "Help with import" and ticket["status"] == "waiting_on_admin"
    ticket_id = ticket["id"]
    assert client.get(f"/api/v1/support/tickets/{ticket_id}", headers=other["headers"]).status_code == 404
    assert client.post(f"/api/v1/support/tickets/{ticket_id}/close", headers=owner["headers"]).status_code == 409
    assert client.get("/api/v1/admin/support/tickets", headers=owner["headers"]).status_code == 403

    admin_headers = platform["headers"]
    queue = client.get("/api/v1/admin/support/tickets?status=waiting_on_admin", headers=admin_headers)
    assert queue.status_code == 200 and queue.json()["total"] == 1
    assert queue.json()["items"][0]["user"]["email"] == owner["user"]["email"]
    assert client.get("/api/v1/admin/support/tickets?status=unknown", headers=admin_headers).status_code == 422
    searched = client.get("/api/v1/admin/support/tickets", headers=admin_headers, params={
        "status": "waiting_on_admin", "search": "  import  ", "user_id": owner["user"]["id"],
    })
    assert searched.status_code == 200 and searched.json()["total"] == 1
    transcript = client.get(f"/api/v1/admin/support/tickets/{ticket_id}", headers=admin_headers)
    assert transcript.status_code == 200 and transcript.json()["message_total"] == 1
    reply = client.post(f"/api/v1/admin/support/tickets/{ticket_id}/messages", headers=admin_headers,
                        json={"body": "We found the import issue."})
    assert reply.status_code == 201 and reply.json()["author_kind"] == "platform_admin"
    assert reply.json()["channel_delivery"] is None
    changed = client.patch(f"/api/v1/admin/support/tickets/{ticket_id}", headers=admin_headers,
                           json={"status": "waiting_on_user", "priority": "high"})
    assert changed.status_code == 200 and changed.json()["priority"] == "high"
    unchanged_priority = client.patch(f"/api/v1/admin/support/tickets/{ticket_id}", headers=admin_headers,
                                      json={"status": "waiting_on_user"})
    assert unchanged_priority.status_code == 200 and unchanged_priority.json()["priority"] == "high"
    assert client.post(f"/api/v1/support/tickets/{ticket_id}/close", headers=owner["headers"]).status_code == 200
    closed = client.post(f"/api/v1/support/tickets/{ticket_id}/close", headers=owner["headers"])
    assert closed.status_code == 200 and closed.json()["status"] == "closed"
    assert client.delete(
        f"/api/v1/admin/support/tickets/{ticket_id}/messages/{uuid.uuid4()}", headers=admin_headers,
    ).status_code == 404

    address = f"support+{ticket_id}@example.dev"
    payload = {
        "to": address, "from_email": owner["user"]["email"],
        "message_id": "<reply-1@example.dev>", "text": "The fix worked, thank you.",
    }
    endpoint = "/api/v1/support/inbound/email"
    assert client.post(endpoint, json=payload).status_code == 401
    headers = {"X-Aiol-Inbound-Token": "mail-secret"}
    for update, expected in (
        ({"to": f"support+{ticket_id}@other.example.dev"},
         "Recipient must use support+<ticket UUID>@ the configured support domain."),
        ({"to": "support+invalid@example.dev"}, "Ticket recipient address is invalid."),
        ({"message_id": "invalid\r\nmessage-id"}, "The inbound Message-ID is invalid."),
    ):
        rejected = client.post(endpoint, headers=headers, json={**payload, **update})
        assert rejected.status_code == 422
        assert rejected.json()["error"]["message"] == expected
    missing = client.post(endpoint, headers=headers, json={**payload, "to": f"support+{uuid.uuid4()}@example.dev"})
    assert missing.status_code == 404
    assert missing.json()["error"]["message"] == "Support conversation not found."

    received = client.post(endpoint, headers=headers, json=payload)
    assert received.status_code == 201, received.text
    assert received.json()["source"] == "email"
    replay = client.post(endpoint, headers=headers, json=payload)
    assert replay.status_code == 201 and replay.json()["id"] == received.json()["id"]
    mismatch = client.post(endpoint, headers=headers, json={**payload, "from_email": other["user"]["email"],
                                                           "message_id": "<wrong-owner@example.test>"})
    assert mismatch.status_code == 403
    other_ticket = client.post("/api/v1/support/tickets", headers=other["headers"], json={
        "subject": "Another tenant", "category": "technical", "priority": "normal",
        "language": "en", "message": "My ticket must remain isolated.",
    })
    assert other_ticket.status_code == 201
    other_id = other_ticket.json()["id"]
    conflict = client.post(endpoint, headers=headers, json={
        **payload, "to": f"support+{other_id}@example.dev", "from_email": other["user"]["email"],
    })
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "CONFLICT"
    row = db_session.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.provider == "webhook", SupportTicketMessage.external_message_id == payload["message_id"],
    )).one()
    assert str(row.id) == received.json()["id"] and str(row.ticket_id) == ticket_id
    assert str(row.organization_id) == owner["organization"]["id"]
    assert client.get(f"/api/v1/support/tickets/{other_id}", headers=owner["headers"]).status_code == 404


def test_admin_pending_upload_limit_and_removal(client, db_session, register_org, monkeypatch, tmp_path):
    from app.api.v1 import support
    from app.services import support_attachment_storage

    owner, platform = register_org(), register_org()
    _admin(db_session, platform)
    monkeypatch.setattr(support, "_MAX_SUPPORT_PENDING_ATTACHMENTS", 1)
    store = support_attachment_storage.SupportAttachmentStore(tmp_path)
    monkeypatch.setattr(support_attachment_storage, "get_support_attachment_store", lambda: store)
    created = client.post("/api/v1/support/tickets", headers=owner["headers"], json={
        "subject": "Attachment limit", "category": "technical", "priority": "normal",
        "language": "en", "message": "Store one pending attachment.",
    })
    assert created.status_code == 201
    ticket_id = created.json()["id"]
    endpoint = f"/api/v1/admin/support/tickets/{ticket_id}/attachments"
    files = {"file": ("details.txt", b"support details", "text/plain")}
    uploaded = client.post(endpoint, headers=platform["headers"], files=files)
    assert uploaded.status_code == 201
    attachment_id = uuid.UUID(uploaded.json()["id"])
    assert client.post(endpoint, headers=platform["headers"], files=files).status_code == 429
    assert client.delete(f"{endpoint}/{attachment_id}", headers=owner["headers"]).status_code == 403
    assert client.delete(f"{endpoint}/{attachment_id}", headers=platform["headers"]).status_code == 204
    assert db_session.get(SupportTicketAttachment, attachment_id) is None
    assert client.delete(f"{endpoint}/{attachment_id}", headers=platform["headers"]).status_code == 404


def test_ticket_and_durable_outbox_survive_dispatch_queue_outages(client, db_session, register_org, monkeypatch):
    from app.workers import tasks

    owner = register_org()

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("simulated queue outage")

    monkeypatch.setattr(tasks.dispatch_email_outbox, "delay", unavailable)
    monkeypatch.setattr(tasks.dispatch_support_channel_outbox, "delay", unavailable)
    response = client.post("/api/v1/support/tickets", headers=owner["headers"], json={
        "subject": "Persistent ticket", "category": "technical", "priority": "normal",
        "language": "en", "message": "Keep the ticket even when workers are unavailable.",
    })
    assert response.status_code == 201, response.text
    ticket_id = uuid.UUID(response.json()["id"])
    row = db_session.get(SupportTicket, ticket_id)
    assert row is not None and row.subject == "Persistent ticket"
    transcript = client.get(f"/api/v1/support/tickets/{ticket_id}", headers=owner["headers"])
    assert transcript.status_code == 200 and transcript.json()["message_total"] == 1


def test_inbound_email_rolls_back_message_and_ticket_when_audit_write_fails(
    client, db_session, register_org, monkeypatch,
):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from app.api.v1 import support
    from app.db.session import get_db

    owner = register_org()
    monkeypatch.setattr(support.settings, "INBOUND_EMAIL_WEBHOOK_SECRET", SecretStr("inbound-fixture"))
    monkeypatch.setattr(support.settings, "SUPPORT_EMAIL", "support@example.dev")
    created = client.post("/api/v1/support/tickets", headers=owner["headers"], json={
        "subject": "Original state", "category": "technical", "priority": "normal",
        "language": "en", "message": "Keep the original transcript if the transaction fails.",
    })
    assert created.status_code == 201
    ticket_id = uuid.UUID(created.json()["id"])
    ticket = db_session.get(SupportTicket, ticket_id)
    original_state = ticket.status, ticket.last_message_at
    message_id = "<transaction-fixture@example.dev>"
    audit_actions = []

    def unavailable_audit(*_args, **kwargs):
        audit_actions.append(kwargs["action"])
        raise RuntimeError("Simulated audit write failure")

    monkeypatch.setattr(support, "record_audit_log", unavailable_audit)
    connection = db_session.connection()

    def request_session():
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            yield session

    with monkeypatch.context() as patch:
        patch.setitem(client.app.dependency_overrides, get_db, request_session)
        failing_request = TestClient(client.app, raise_server_exceptions=False)
        failed = failing_request.post("/api/v1/support/inbound/email", headers={
            "X-Aiol-Inbound-Token": "inbound-fixture",
        }, json={
            "to": f"support+{ticket_id}@example.dev", "from_email": owner["user"]["email"],
            "message_id": message_id, "text": "Roll back this inbound reply.",
        })
    assert failed.status_code == 500
    assert audit_actions == ["support_ticket.email_reply_received"]
    db_session.refresh(ticket)
    assert (ticket.status, ticket.last_message_at) == original_state
    assert db_session.scalar(select(SupportTicketMessage).where(
        SupportTicketMessage.external_message_id == message_id,
    )) is None


def test_telegram_link_webhook_and_admin_delivery_views(client, db_session, register_org, monkeypatch):
    _provider_config(monkeypatch)
    account, platform = register_org(), register_org()
    _admin(db_session, platform)
    import app.api.v1.support_channels as api
    notices = []
    monkeypatch.setattr(api, "_safe_notice", lambda channel, recipient, text, **kw: notices.append((channel, recipient, text)))

    listing = client.get("/api/v1/support/channels", headers=account["headers"])
    assert listing.status_code == 200 and {x["channel"] for x in listing.json()["items"]} == {"telegram", "whatsapp"}
    created = client.post("/api/v1/support/channels/telegram/link", headers=account["headers"])
    assert created.status_code == 201, created.text
    token = parse_qs(urlsplit(created.json()["link_url"]).query)["start"][0]
    user = db_session.get(User, uuid.UUID(account["user"]["id"]))
    paired, was_created = channels.consume_link_token(
        db_session, channel="telegram", raw_token=token, external_chat_id="tg-500",
        external_user_id="tg-500", display_name="Support Customer",
    )
    assert was_created and paired.user_id == user.id
    db_session.commit()
    assert client.post("/api/v1/support/channels/unsupported/link", headers=account["headers"]).status_code == 404

    webhook = "/api/v1/support/webhooks/telegram"
    invalid_secret = client.post(webhook, json={"message": {}}, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
    assert invalid_secret.status_code == 401
    accepted = client.post(webhook, json={"update_id": 1, "message": {
        "message_id": 10, "chat": {"type": "private", "id": "tg-500"},
        "from": {"id": "tg-500", "first_name": "Test"}, "text": "Please help.",
    }}, headers={"X-Telegram-Bot-Api-Secret-Token": "t" * 32})
    assert accepted.status_code == 200 and accepted.json() == {"ok": True}
    assert db_session.scalar(select(SupportTicketMessage).where(
        SupportTicketMessage.provider == "telegram", SupportTicketMessage.external_message_id == "tg-500:10",
    )) is not None
    unsupported = client.post(webhook, json={"message": {
        "chat": {"type": "private", "id": "tg-500"}, "sticker": {"file_id": "sticker"},
    }}, headers={"X-Telegram-Bot-Api-Secret-Token": "t" * 32})
    assert unsupported.status_code == 200 and len(notices) == 1

    status = client.get("/api/v1/admin/support/channels/status", headers=platform["headers"])
    assert status.status_code == 200 and status.json()["providers"][0]["configured"] is True
    assert client.get("/api/v1/admin/support/channels/status", headers=account["headers"]).status_code == 403
    outbox = client.get("/api/v1/admin/support/channels/outbox?status=pending", headers=platform["headers"])
    assert outbox.status_code == 200 and outbox.json()["items"] == []
    assert client.get("/api/v1/admin/support/channels/outbox?status=bad", headers=platform["headers"]).status_code == 422

    from app.workers import tasks

    wakes = []
    monkeypatch.setattr(tasks.dispatch_support_channel_outbox, "delay", lambda: wakes.append(True))
    ticket = db_session.scalars(select(SupportTicket).where(SupportTicket.channel_link_id == paired.id)).one()
    reply = client.post(f"/api/v1/admin/support/tickets/{ticket.id}/messages", headers=platform["headers"],
                        json={"body": "We received your request."})
    assert reply.status_code == 201 and reply.json()["channel_delivery"] == "queued"
    assert wakes == [True]
    pending = client.get("/api/v1/admin/support/channels/outbox?status=pending", headers=platform["headers"])
    assert pending.status_code == 200
    [item] = pending.json()["items"]
    assert item["provider"] == "telegram" and item["status"] == "pending"
    stored = db_session.get(SupportChannelOutbox, uuid.UUID(item["id"]))
    assert stored.message_id == uuid.UUID(reply.json()["id"])
    assert stored.organization_id == ticket.organization_id


def test_whatsapp_webhook_verification_and_signed_event_processing(client, db_session, register_org, monkeypatch):
    _provider_config(monkeypatch)
    account = register_org()
    _paired_link(db_session, account, "whatsapp", "15551234567")
    db_session.commit()
    import app.api.v1.support_channels as api
    notices = []
    monkeypatch.setattr(api, "_safe_notice", lambda channel, recipient, text, **kw: notices.append(text))

    verify = "/api/v1/support/webhooks/whatsapp"
    assert client.get(verify, params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "c"}).status_code == 403
    confirmed = client.get(verify, params={"hub.mode": "subscribe", "hub.verify_token": "verify-123", "hub.challenge": "proof"})
    assert confirmed.status_code == 200 and confirmed.text == "proof"

    endpoint = "/api/v1/support/webhooks/whatsapp"
    assert client.post(endpoint, content=b"{}", headers={"X-Hub-Signature-256": "sha256=" + "0" * 64}).status_code == 401
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "phone-123"},
            "contacts": [{"wa_id": "15551234567", "profile": {"name": "WA Customer"}}],
            "messages": [{"from": "15551234567", "id": "wamid.1", "timestamp": "bad-time",
                          "type": "interactive", "interactive": {"button_reply": {"title": "Need a person"}}}],
        }}]}],
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    sig = "sha256=" + hmac.new(b"whatsapp-secret", body, hashlib.sha256).hexdigest()
    response = client.post(endpoint, content=body, headers={"X-Hub-Signature-256": sig})
    assert response.status_code == 200 and response.json() == {"accepted": 1}
    message = db_session.scalar(select(SupportTicketMessage).where(
        SupportTicketMessage.provider == "whatsapp", SupportTicketMessage.external_message_id == "wamid.1",
    ))
    assert message is not None and message.body == "Need a person"
    assert db_session.scalar(select(SupportTicket).where(SupportTicket.id == message.ticket_id)).language == "en"
    assert client.post(endpoint, content=b'{"object":"other"}', headers={
        "X-Hub-Signature-256": "sha256=" + hmac.new(b"whatsapp-secret", b'{"object":"other"}', hashlib.sha256).hexdigest(),
    }).json() == {"accepted": 0}


def test_channel_controls_map_configuration_pairing_and_admin_retry_errors(
    client, db_session, register_org, monkeypatch,
):
    _provider_config(monkeypatch)
    owner, platform = register_org(), register_org()
    _admin(db_session, platform)
    assert client.get("/api/v1/support/channels", headers=owner["headers"]).status_code == 200
    assert client.delete("/api/v1/support/channels/sms", headers=owner["headers"]).status_code == 404
    monkeypatch.setattr(channels.settings, "TELEGRAM_BOT_TOKEN", None)
    unavailable = client.post("/api/v1/support/channels/telegram/link", headers=owner["headers"])
    assert unavailable.status_code == 503
    _provider_config(monkeypatch)

    original_create = channels.create_link

    def conflict(*_args, **_kwargs):
        raise channels.ChannelPairingError("a link is already active")

    monkeypatch.setattr(channels, "create_link", conflict)
    pairing = client.post("/api/v1/support/channels/telegram/link", headers=owner["headers"])
    assert pairing.status_code == 409
    monkeypatch.setattr(channels, "create_link", original_create)

    user = db_session.get(User, uuid.UUID(owner["user"]["id"]))
    link = _paired_link(db_session, owner, "telegram", "retry-chat")
    ticket = SupportTicket(
        organization_id=user.organization_id, user_id=user.id, subject="Retry status",
        category="technical", priority="normal", status="waiting_on_admin", language="en",
        last_message_at=datetime.now(timezone.utc),
    )
    db_session.add(ticket)
    db_session.flush()
    message = SupportTicketMessage(
        organization_id=user.organization_id, ticket_id=ticket.id, author_kind="platform_admin",
        source="dashboard", body="A reply awaiting retry.",
    )
    db_session.add(message)
    db_session.flush()
    outbox = SupportChannelOutbox(
        organization_id=user.organization_id, message_id=message.id, link_id=link.id,
        provider="telegram", status="blocked", attempts=2, last_error="channel disconnected",
    )
    db_session.add(outbox)
    db_session.flush()
    path = f"/api/v1/admin/support/channels/outbox/{outbox.id}/retry"
    assert client.post(path, headers=owner["headers"]).status_code == 403
    assert client.post(f"/api/v1/admin/support/channels/outbox/{uuid.uuid4()}/retry",
                       headers=platform["headers"]).status_code == 404
    retried = client.post(path, headers=platform["headers"])
    assert retried.status_code == 200 and retried.json()["status"] == "pending"
    status = client.get("/api/v1/admin/support/channels/outbox?status=pending", headers=platform["headers"])
    assert status.status_code == 200 and any(row["id"] == str(outbox.id) for row in status.json()["items"])


def test_telegram_webhook_rejects_bad_updates_and_handles_stale_media_retries(
    client, db_session, register_org, monkeypatch,
):
    _provider_config(monkeypatch)
    account = register_org()
    notices = []
    monkeypatch.setattr(__import__("app.api.v1.support_channels", fromlist=["_safe_notice"]), "_safe_notice",
                        lambda channel, recipient, text, **_kwargs: notices.append((channel, recipient, text)))
    endpoint = "/api/v1/support/webhooks/telegram"
    secret = {"X-Telegram-Bot-Api-Secret-Token": "t" * 32}
    assert client.post(endpoint, content=b"not-json", headers=secret).status_code == 400
    assert client.post(endpoint, json=[], headers=secret).status_code == 400
    assert client.post(endpoint, json={"edited_message": {}}, headers=secret).json() == {"ok": True}
    assert client.post(endpoint, json={"message": {"chat": {"type": "group", "id": "group"}}},
                       headers=secret).json() == {"ok": True}
    assert client.post(endpoint, json={"message": {
        "message_id": 1, "chat": {"type": "private", "id": "notice-chat"},
        "sticker": {"file_id": "sticker"},
    }}, headers=secret).json() == {"ok": True}
    assert client.post(endpoint, json={"message": {
        "message_id": 2, "chat": {"type": "private", "id": "notice-chat"}, "text": "/start",
    }}, headers=secret).json() == {"ok": True}
    assert client.post(endpoint, json={"message": {
        "message_id": 3, "chat": {"type": "private", "id": "notice-chat"}, "text": "/start stale-token",
    }}, headers=secret).json() == {"ok": True}
    assert client.post(endpoint, json={"message": {
        "message_id": 4, "chat": {"type": "private", "id": "unlinked"}, "text": "Please help.",
    }}, headers=secret).json() == {"ok": True}
    assert client.post(endpoint, json={"message": {
        "message_id": 5, "chat": {"type": "private", "id": "long"}, "text": "x" * 8001,
    }}, headers=secret).json() == {"ok": True}
    assert len(notices) >= 5

    _paired_link(db_session, account, "telegram", "media-chat")
    import app.services.support_channel_service as service

    def blocked(*_args, **_kwargs):
        raise channels.ChannelDeliveryError("unsupported file", blocked=True)

    monkeypatch.setattr(service, "download_telegram_media", blocked)
    message = {"message_id": 6, "chat": {"type": "private", "id": "media-chat"},
               "document": {"file_id": "file"}}
    accepted = client.post(endpoint, json={"message": message}, headers=secret)
    assert accepted.status_code == 200 and accepted.json() == {"ok": True}
    monkeypatch.setattr(service, "download_telegram_media", lambda *_args, **_kwargs:
                        (_ for _ in ()).throw(channels.ChannelDeliveryError("provider timeout")))
    unavailable = client.post(endpoint, json={"message": {**message, "message_id": 7}}, headers=secret)
    assert unavailable.status_code == 503


def test_vacation_support_controls_normalize_answers_and_queue_only_configured_fallbacks(
    client, db_session, register_org, monkeypatch,
):
    from sqlalchemy import select

    from app.api.v1 import support
    from app.models.ai_center import AIRoutingPolicy
    from app.models.support_ticket import SupportTicket, SupportTicketMessage

    user, platform, other_platform = register_org(), register_org(), register_org()
    _admin(db_session, platform)
    _admin(db_session, other_platform)
    policy = AIRoutingPolicy(
        organization_id=uuid.UUID(platform["organization"]["id"]),
        name=f"vacation-policy-{uuid.uuid4()}", mode="manual_single",
    )
    foreign_policy = AIRoutingPolicy(
        organization_id=uuid.UUID(other_platform["organization"]["id"]),
        name=f"foreign-vacation-policy-{uuid.uuid4()}", mode="manual_single",
    )
    db_session.add_all([policy, foreign_policy])
    db_session.flush()
    kicks, email_kicks = [], []
    monkeypatch.setattr(support, "_kick_support_dialogue", lambda _db, args: kicks.append(args))
    monkeypatch.setattr(support, "_kick_email_outbox", lambda: email_kicks.append(True))

    endpoint = "/api/v1/admin/support/vacation"
    assert client.get(endpoint, headers=user["headers"]).status_code == 403
    initial = client.get(endpoint, headers=platform["headers"])
    assert initial.status_code == 200 and initial.json()["enabled"] is False
    assert client.get("/api/v1/support/assistant-status", headers=user["headers"]).json() == {
        "enabled": False, "ai_assistant_enabled": False,
    }
    payload = {
        "enabled": True,
        "policy_id": str(policy.id),
        "answers": [{"question": "How do I reset?", "answer": "Use the reset link.", "language": "en"}],
    }
    cross_tenant = {**payload, "policy_id": str(foreign_policy.id)}
    assert client.put(endpoint, headers=platform["headers"], json=cross_tenant).status_code == 422
    saved = client.put(endpoint, headers=platform["headers"], json=payload)
    assert saved.status_code == 200 and saved.json()["enabled"] is True
    assert client.get("/api/v1/support/assistant-status", headers=user["headers"]).json() == {
        "enabled": True, "ai_assistant_enabled": True,
    }

    ticket = client.post("/api/v1/support/tickets", headers=user["headers"], json={
        "subject": "Reset question", "category": "technical", "priority": "normal",
        "language": "en", "message": "ＨＯＷ   DO I RESET??",
    })
    assert ticket.status_code == 201, ticket.text
    ticket_id = uuid.UUID(ticket.json()["id"])
    messages = db_session.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == ticket_id,
    )).all()
    user_messages = [row.body for row in messages if row.author_kind == "user"]
    assistant_messages = [row.body for row in messages if row.author_kind == "assistant"]
    assert user_messages == ["ＨＯＷ   DO I RESET??"]
    assert assistant_messages == ["Use the reset link."]
    assert db_session.get(SupportTicket, ticket_id).status == "waiting_on_user"
    assert kicks == []

    unmatched = client.post("/api/v1/support/tickets", headers=user["headers"], json={
        "subject": "Unmatched question", "category": "technical", "priority": "normal",
        "language": "en", "message": "Could you explain storage quotas?",
    })
    assert unmatched.status_code == 201
    assert kicks and kicks[-1]["policy_id"] == str(policy.id)
    pending = db_session.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == uuid.UUID(unmatched.json()["id"]),
        SupportTicketMessage.author_kind == "assistant",
    )).one()
    from app.services.support_dialogue import pending_message
    assert pending.body == pending_message("en")
    assert len(email_kicks) == 2
    previous_generation = client.get(endpoint, headers=platform["headers"]).json()["generation"]
    disabled = client.put(endpoint, headers=platform["headers"], json={"enabled": False, "answers": []})
    assert disabled.status_code == 200
    current = client.get(endpoint, headers=platform["headers"]).json()
    assert current["policy_id"] is None and current["generation"] == previous_generation + 1


def test_platform_admin_can_remove_only_messages_and_tickets_in_selected_support_thread(
    client, db_session, register_org, monkeypatch,
):
    from sqlalchemy import select

    from app.api.v1 import support
    from app.models.support_ticket import SupportTicket, SupportTicketMessage

    customer, platform = register_org(), register_org()
    _admin(db_session, platform)
    monkeypatch.setattr(support, "_kick_email_outbox", lambda: None)
    created = client.post("/api/v1/support/tickets", headers=customer["headers"], json={
        "subject": "Cleanup request", "category": "technical", "priority": "normal",
        "language": "en", "message": "Please close this thread after review.",
    })
    assert created.status_code == 201
    ticket_id = uuid.UUID(created.json()["id"])
    original_message_id = uuid.UUID(created.json()["messages"][0]["id"])
    headers = platform["headers"]
    message_url = f"/api/v1/admin/support/tickets/{ticket_id}/messages/{original_message_id}"
    assert client.delete(message_url, headers=customer["headers"]).status_code == 403
    assert client.delete(f"/api/v1/admin/support/tickets/{uuid.uuid4()}", headers=headers).status_code == 404
    assert client.delete(message_url, headers=headers).status_code == 204
    assert db_session.scalar(select(SupportTicketMessage).where(
        SupportTicketMessage.id == original_message_id,
    )) is None
    remaining = SupportTicketMessage(
        organization_id=uuid.UUID(customer["organization"]["id"]), ticket_id=ticket_id,
        author_kind="platform_admin", source="dashboard", body="Reviewed and resolved.",
    )
    db_session.add(remaining)
    db_session.flush()
    remaining_id = remaining.id
    removed = client.delete(f"/api/v1/admin/support/tickets/{ticket_id}", headers=headers)
    assert removed.status_code == 204
    db_session.expire_all()
    assert db_session.get(SupportTicket, ticket_id) is None
    assert db_session.scalar(select(SupportTicketMessage.id).where(
        SupportTicketMessage.id == remaining_id,
    )) is None


def test_whatsapp_webhook_handles_untrusted_events_idempotency_and_media_failures(
    client, db_session, register_org, monkeypatch,
):
    import app.api.v1.support_channels as api

    _provider_config(monkeypatch)
    owner = register_org()
    _paired_link(db_session, owner, "whatsapp", "15551234567")
    db_session.commit()
    notices = []
    monkeypatch.setattr(api, "_safe_notice", lambda channel, recipient, text, **kw:
                        notices.append((channel, recipient, text)))
    endpoint = "/api/v1/support/webhooks/whatsapp"

    def post_signed(payload):
        body = json.dumps(payload, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(b"whatsapp-secret", body, hashlib.sha256).hexdigest()
        return client.post(endpoint, content=body, headers={"X-Hub-Signature-256": signature})

    monkeypatch.setattr(channels.settings, "WHATSAPP_APP_SECRET", None)
    assert client.post(endpoint, content=b"{}", headers={"X-Hub-Signature-256": "sha256=" + "0" * 64}).status_code == 503
    _provider_config(monkeypatch)
    malformed = b"not-json"
    signature = "sha256=" + hmac.new(b"whatsapp-secret", malformed, hashlib.sha256).hexdigest()
    assert client.post(endpoint, content=malformed, headers={"X-Hub-Signature-256": signature}).status_code == 400
    assert post_signed({"object": "another_business"}).json() == {"accepted": 0}

    base = {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "phone-123"},
            "contacts": [{"wa_id": "15551234567", "profile": {"name": "WA customer"}}],
            "messages": [],
        }}]}],
    }
    wrong_phone = json.loads(json.dumps(base))
    wrong_phone["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "other-phone"
    assert post_signed(wrong_phone).json() == {"accepted": 0}

    value = base["entry"][0]["changes"][0]["value"]
    value["messages"] = [
        {"from": "15551234567", "id": "wamid-text-1", "timestamp": "17999999999",
         "type": "text", "text": {"body": "Please check this invoice."}},
        {"from": "15550000000", "id": "wamid-unlinked-media", "timestamp": "bad",
         "type": "image", "image": {"id": "unlinked-media"}},
        {"from": "15551234567", "id": "wamid-unsupported", "timestamp": "0",
         "type": "location", "location": {"latitude": 1, "longitude": 2}},
        {"from": "15551234567", "id": "wamid-connect", "timestamp": "0",
         "type": "text", "text": {"body": "AIOL CONNECT stale-token"}},
    ]
    accepted = post_signed(base)
    assert accepted.status_code == 200 and accepted.json() == {"accepted": 4}
    assert len(notices) >= 3

    repeated = post_signed({
        **base,
        "entry": [{"changes": [{"value": {**value, "messages": [value["messages"][0]]}}]}],
    })
    assert repeated.status_code == 200 and repeated.json() == {"accepted": 1}
    assert db_session.scalar(select(SupportTicketMessage.id).where(
        SupportTicketMessage.provider == "whatsapp",
        SupportTicketMessage.external_message_id == "wamid-text-1",
    )) is not None

    def blocked(*_args, **_kwargs):
        raise channels.ChannelDeliveryError("unsupported media", blocked=True)

    monkeypatch.setattr(channels, "download_whatsapp_media", blocked)
    limited = post_signed({
        **base,
        "entry": [{"changes": [{"value": {**value, "messages": [{
            "from": "15551234567", "id": "wamid-large", "timestamp": "0",
            "type": "document", "document": {"id": "too-large"},
        }]}}]}],
    })
    assert limited.status_code == 200 and limited.json() == {"accepted": 1}

    def transient(*_args, **_kwargs):
        raise channels.ChannelDeliveryError("provider timeout")

    monkeypatch.setattr(channels, "download_whatsapp_media", transient)
    unavailable = post_signed({
        **base,
        "entry": [{"changes": [{"value": {**value, "messages": [{
            "from": "15551234567", "id": "wamid-retry", "timestamp": "0",
            "type": "document", "document": {"id": "retry-file"},
        }]}}]}],
    })
    assert unavailable.status_code == 503
