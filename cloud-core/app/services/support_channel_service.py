"""Secure Telegram and WhatsApp adapters for the durable support-ticket inbox.

Provider credentials stay in server environment settings. The database stores only
one-time token hashes and non-secret account identifiers. Outbound support replies
are delivered from a retryable database outbox.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.support_channel import SupportChannelLink, SupportChannelLinkToken, SupportChannelOutbox
from app.models.support_ticket import SupportTicket, SupportTicketMessage
from app.models.user import User
from app.services import email_campaign_service
from app.services.audit import record_audit_log

SUPPORTED_CHANNELS = ("telegram", "whatsapp")
LINK_TOKEN_TTL_SECONDS = 600
WHATSAPP_FREEFORM_WINDOW = timedelta(hours=24)
OUTBOX_MAX_ATTEMPTS = 8


class ChannelNotConfigured(ValueError):
    pass


class ChannelPairingError(ValueError):
    pass


class ChannelDeliveryError(RuntimeError):
    def __init__(self, message: str, *, blocked: bool = False):
        super().__init__(message)
        self.blocked = blocked


def _secret(name: str) -> str:
    value = getattr(settings, name, None)
    if value is None:
        return ""
    return value.get_secret_value().strip() if hasattr(value, "get_secret_value") else str(value).strip()


def channel_config(channel: str) -> dict[str, Any]:
    if channel == "telegram":
        missing = []
        if not _secret("TELEGRAM_BOT_TOKEN"):
            missing.append("TELEGRAM_BOT_TOKEN")
        webhook_secret = _secret("TELEGRAM_WEBHOOK_SECRET")
        if not webhook_secret:
            missing.append("TELEGRAM_WEBHOOK_SECRET")
        elif not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", webhook_secret):
            missing.append("TELEGRAM_WEBHOOK_SECRET (invalid)")
        username = (getattr(settings, "TELEGRAM_BOT_USERNAME", None) or "").strip().lstrip("@")
        if not (getattr(settings, "PUBLIC_BASE_URL", None) or "").strip():
            missing.append("PUBLIC_BASE_URL")
        if not username:
            missing.append("TELEGRAM_BOT_USERNAME")
        elif not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            missing.append("TELEGRAM_BOT_USERNAME (invalid)")
        return {"configured": not missing, "missing": missing, "username": username}
    if channel == "whatsapp":
        names = (
            "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
            "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_BUSINESS_PHONE",
        )
        missing = [name for name in names if not _secret(name)]
        if not (getattr(settings, "PUBLIC_BASE_URL", None) or "").strip():
            missing.append("PUBLIC_BASE_URL")
        version = (getattr(settings, "WHATSAPP_GRAPH_API_VERSION", "") or "").strip()
        if not re.fullmatch(r"v\d+\.\d+", version):
            missing.append("WHATSAPP_GRAPH_API_VERSION (invalid)")
        phone = re.sub(r"\D", "", getattr(settings, "WHATSAPP_BUSINESS_PHONE", "") or "")
        if phone and not (8 <= len(phone) <= 15):
            missing.append("WHATSAPP_BUSINESS_PHONE (invalid)")
        return {"configured": not missing, "missing": missing, "business_phone": phone}
    raise ValueError("Unsupported support channel.")


def _require_configured(channel: str) -> dict[str, Any]:
    info = channel_config(channel)
    if not info["configured"]:
        names = ", ".join(info["missing"])
        raise ChannelNotConfigured(f"{channel.title()} support is not configured on the server: {names}.")
    return info


def list_user_channels(db: Session, user: User) -> dict[str, Any]:
    items = []
    for channel in SUPPORTED_CHANNELS:
        info = channel_config(channel)
        link = db.scalar(select(SupportChannelLink).where(
            SupportChannelLink.organization_id == user.organization_id,
            SupportChannelLink.user_id == user.id,
            SupportChannelLink.channel == channel,
            SupportChannelLink.revoked_at.is_(None),
        ))
        external_suffix = None
        if link:
            external_suffix = link.external_chat_id[-4:]
        items.append({
            "channel": channel,
            "configured": info["configured"],
            "linked": link is not None,
            "display_name": link.display_name if link else None,
            "account_hint": f"••••{external_suffix}" if external_suffix else None,
            "linked_at": link.linked_at.isoformat() if link else None,
            "last_inbound_at": link.last_inbound_at.isoformat() if link and link.last_inbound_at else None,
            "last_outbound_at": link.last_outbound_at.isoformat() if link and link.last_outbound_at else None,
        })
    return {"items": items}


def create_link(db: Session, user: User, channel: str) -> dict[str, Any]:
    info = _require_configured(channel)
    existing = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.organization_id == user.organization_id,
        SupportChannelLink.user_id == user.id,
        SupportChannelLink.channel == channel,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if existing is not None:
        raise ChannelPairingError(f"Unlink the existing {channel.title()} account before connecting another.")
    now = datetime.now(timezone.utc)
    # A user gets only the newest active pairing link for this provider.
    db.execute(update(SupportChannelLinkToken).where(
        SupportChannelLinkToken.organization_id == user.organization_id,
        SupportChannelLinkToken.user_id == user.id,
        SupportChannelLinkToken.channel == channel,
        SupportChannelLinkToken.consumed_at.is_(None),
        SupportChannelLinkToken.expires_at > now,
    ).values(expires_at=now))
    raw_token = secrets.token_urlsafe(24)  # 32 URL-safe characters; within Telegram's 64-character start payload.
    expires_at = now + timedelta(seconds=LINK_TOKEN_TTL_SECONDS)
    token_row = SupportChannelLinkToken(
        organization_id=user.organization_id,
        user_id=user.id,
        channel=channel,
        token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
        expires_at=expires_at,
    )
    db.add(token_row)
    db.commit()
    if channel == "telegram":
        url = f"https://t.me/{info['username']}?start={raw_token}"
        instruction = "Open the bot and press Start within 10 minutes."
    else:
        text = f"AIOL CONNECT {raw_token}"
        url = f"https://wa.me/{info['business_phone']}?text={urllib.parse.quote(text, safe='')}"
        instruction = "Review the prefilled message and tap Send within 10 minutes."
    return {
        "channel": channel,
        "link_url": url,
        "expires_at": expires_at.isoformat(),
        "instruction": instruction,
    }


def unlink(db: Session, user: User, channel: str) -> bool:
    row = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.organization_id == user.organization_id,
        SupportChannelLink.user_id == user.id,
        SupportChannelLink.channel == channel,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if row is None:
        return False
    row.revoked_at = datetime.now(timezone.utc)
    # Pending replies to a disconnected account are never delivered.
    pending = db.scalars(select(SupportChannelOutbox).where(
        SupportChannelOutbox.link_id == row.id,
        SupportChannelOutbox.status.in_(("pending", "sending")),
    ).with_for_update()).all()
    for message in pending:
        message.status = "blocked"
        message.last_error = "The user disconnected this channel."
        message.next_attempt_at = None
        message.locked_until = None
    record_audit_log(
        db, organization_id=user.organization_id, user_id=user.id,
        action="support_channel.unlinked", resource_type="support_channel",
        resource_id=row.id, new_value={"channel": channel},
    )
    db.commit()
    return True


def consume_link_token(
    db: Session,
    *,
    channel: str,
    raw_token: str,
    external_chat_id: str,
    external_user_id: str | None,
    display_name: str | None,
    now: datetime | None = None,
) -> tuple[SupportChannelLink, bool] | None:
    if channel not in SUPPORTED_CHANNELS or not raw_token or len(raw_token) > 64:
        return None
    event_at = now or datetime.now(timezone.utc)
    actual_now = datetime.now(timezone.utc)
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    token = db.scalar(select(SupportChannelLinkToken).where(
        SupportChannelLinkToken.channel == channel,
        SupportChannelLinkToken.token_hash == digest,
    ).with_for_update())
    if token is None:
        return None

    # Provider webhook retries may redeliver the successful /start or CONNECT event.
    # A consumed token can only acknowledge the same linked provider identity.
    if token.consumed_at is not None:
        current = db.scalar(select(SupportChannelLink).where(
            SupportChannelLink.organization_id == token.organization_id,
            SupportChannelLink.user_id == token.user_id,
            SupportChannelLink.channel == channel,
            SupportChannelLink.external_chat_id == external_chat_id,
            SupportChannelLink.revoked_at.is_(None),
        ))
        return (current, False) if current else None
    if token.expires_at <= actual_now:
        return None
    user = db.scalar(select(User).where(
        User.id == token.user_id,
        User.organization_id == token.organization_id,
    ).with_for_update())
    if user is None:
        return None

    by_external = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.channel == channel,
        SupportChannelLink.external_chat_id == external_chat_id,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if by_external is not None:
        if by_external.user_id != token.user_id or by_external.organization_id != token.organization_id:
            return None
        token.consumed_at = actual_now
        return by_external, False

    current = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.organization_id == token.organization_id,
        SupportChannelLink.user_id == token.user_id,
        SupportChannelLink.channel == channel,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if current is not None:
        return None

    link = SupportChannelLink(
        organization_id=token.organization_id,
        user_id=token.user_id,
        channel=channel,
        external_chat_id=external_chat_id,
        external_user_id=external_user_id,
        display_name=(display_name or "").strip()[:120] or None,
        linked_at=actual_now,
        last_inbound_at=event_at if channel == "whatsapp" else None,
    )
    token.consumed_at = actual_now
    db.add(link)
    db.flush()
    record_audit_log(
        db, organization_id=token.organization_id, user_id=token.user_id,
        action="support_channel.linked", resource_type="support_channel",
        resource_id=link.id, new_value={"channel": channel},
    )
    return link, True


def enqueue_admin_reply(db: Session, ticket: SupportTicket, message: SupportTicketMessage) -> bool:
    if ticket.channel_link_id is None:
        return False
    link = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.id == ticket.channel_link_id,
        SupportChannelLink.organization_id == ticket.organization_id,
        SupportChannelLink.user_id == ticket.user_id,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if link is None:
        return False
    already = db.scalar(select(SupportChannelOutbox.id).where(
        SupportChannelOutbox.message_id == message.id,
    ))
    if already is not None:
        return True
    db.add(SupportChannelOutbox(
        message_id=message.id,
        link_id=link.id,
        provider=link.channel,
        status="pending",
        next_attempt_at=datetime.now(timezone.utc),
    ))
    return True


def _guess_language(text: str) -> str:
    return "fa" if re.search(r"[\u0600-\u06ff]", text) else "en"


def _extract_telegram_text(message: dict[str, Any]) -> str | None:
    body = message.get("text")
    if not isinstance(body, str):
        return None
    return body.strip()


def _get_or_create_ticket(db: Session, link: SupportChannelLink, user: User, text: str, now: datetime) -> SupportTicket:
    ticket = db.scalar(select(SupportTicket).where(
        SupportTicket.organization_id == link.organization_id,
        SupportTicket.user_id == link.user_id,
        SupportTicket.channel_link_id == link.id,
        SupportTicket.status.in_(("open", "waiting_on_user", "waiting_on_admin")),
    ).order_by(SupportTicket.last_message_at.desc(), SupportTicket.id.desc())
     .with_for_update().limit(1))
    if ticket is not None:
        return ticket
    ticket = SupportTicket(
        organization_id=link.organization_id,
        user_id=link.user_id,
        subject=f"{link.channel.title()} support",
        category="other",
        priority="normal",
        status="waiting_on_admin",
        language=_guess_language(text),
        last_message_at=now,
        channel_link_id=link.id,
        channel_provider=link.channel,
    )
    db.add(ticket)
    db.flush()
    return ticket


def ingest_text_message(
    db: Session,
    *,
    channel: str,
    external_chat_id: str,
    external_user_id: str | None,
    external_message_id: str,
    text: str,
    display_name: str | None = None,
    now: datetime | None = None,
    received_at: datetime | None = None,
) -> dict[str, Any]:
    if channel not in SUPPORTED_CHANNELS:
        raise ValueError("Unsupported support channel.")
    event_at = now or datetime.now(timezone.utc)
    received_at = received_at or datetime.now(timezone.utc)
    text = (text or "").strip()
    if not text:
        return {"state": "empty"}
    if len(text) > 8000:
        return {"state": "too_long"}
    if not external_chat_id or not external_message_id:
        return {"state": "invalid"}

    prior = db.scalar(select(SupportTicketMessage.id).where(
        SupportTicketMessage.provider == channel,
        SupportTicketMessage.external_message_id == external_message_id,
    ))
    if prior:
        return {"state": "duplicate"}
    link = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.channel == channel,
        SupportChannelLink.external_chat_id == external_chat_id,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if link is None:
        return {"state": "unlinked"}
    user = db.scalar(select(User).where(
        User.id == link.user_id,
        User.organization_id == link.organization_id,
    ))
    if user is None:
        return {"state": "unlinked"}

    ticket = _get_or_create_ticket(db, link, user, text, received_at)
    row = SupportTicketMessage(
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        author_user_id=user.id,
        author_kind="user",
        source=channel,
        body=text,
        provider=channel,
        external_message_id=external_message_id,
        created_at=event_at,
    )
    ticket.last_message_at = received_at
    ticket.channel_provider = link.channel
    ticket.channel_link_id = link.id
    ticket.closed_at = None
    ticket.status = "waiting_on_admin"
    if link.last_inbound_at is None or event_at > link.last_inbound_at:
        link.last_inbound_at = event_at
    if display_name and not link.display_name:
        link.display_name = display_name.strip()[:120] or None
    db.add(row)
    db.flush()
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
    record_audit_log(
        db, organization_id=ticket.organization_id, user_id=user.id,
        action="support_channel.message_received", resource_type="support_ticket",
        resource_id=ticket.id, new_value={"channel": channel, "provider_message_id": external_message_id},
    )
    return {"state": "received", "ticket_id": str(ticket.id), "message_id": str(row.id), "user_id": str(user.id)}


def record_inbound_activity(
    db: Session, *, channel: str, external_chat_id: str, event_at: datetime,
) -> SupportChannelLink | None:
    link = db.scalar(select(SupportChannelLink).where(
        SupportChannelLink.channel == channel,
        SupportChannelLink.external_chat_id == external_chat_id,
        SupportChannelLink.revoked_at.is_(None),
    ).with_for_update())
    if link is not None and (link.last_inbound_at is None or event_at > link.last_inbound_at):
        link.last_inbound_at = event_at
    return link


def _request_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    request_headers.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=request_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ChannelDeliveryError("The provider returned an oversized response.", blocked=True)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ChannelDeliveryError("The provider returned an invalid response.", blocked=True)
            return data
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception:  # noqa: BLE001
            pass
        raise ChannelDeliveryError(
            f"The provider rejected the message (HTTP {code}).",
            blocked=(code < 500 and code != 429),
        ) from None
    except urllib.error.URLError:
        raise ChannelDeliveryError("The provider is temporarily unreachable.") from None
    except TimeoutError:
        raise ChannelDeliveryError("The provider request timed out.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ChannelDeliveryError("The provider returned an invalid response.", blocked=True) from None


def _telegram_send(chat_id: str, text: str) -> str:
    _require_configured("telegram")
    token = _secret("TELEGRAM_BOT_TOKEN")
    result = _request_json(
        f"https://api.telegram.org/bot{token}/sendMessage",
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
    )
    if result.get("ok") is not True:
        raise ChannelDeliveryError("Telegram did not accept the message.", blocked=True)
    message = result.get("result") or {}
    message_id = message.get("message_id")
    if message_id is None:
        raise ChannelDeliveryError("Telegram did not return a message identifier.", blocked=True)
    return str(message_id)


def _whatsapp_send(link: SupportChannelLink, text: str, now: datetime) -> str:
    _require_configured("whatsapp")
    phone_number_id = _secret("WHATSAPP_PHONE_NUMBER_ID")
    version = (getattr(settings, "WHATSAPP_GRAPH_API_VERSION", "v27.0") or "v27.0").strip()
    if not re.fullmatch(r"v\d+\.\d+", version):
        raise ChannelDeliveryError("WhatsApp Graph API version is invalid.", blocked=True)
    access_token = _secret("WHATSAPP_ACCESS_TOKEN")
    payload: dict[str, Any] = {"messaging_product": "whatsapp", "to": link.external_chat_id}
    last_inbound = link.last_inbound_at
    if last_inbound is not None and last_inbound.tzinfo is None:
        last_inbound = last_inbound.replace(tzinfo=timezone.utc)
    within_window = last_inbound is not None and now - last_inbound <= WHATSAPP_FREEFORM_WINDOW
    if within_window:
        payload.update({"type": "text", "text": {"preview_url": False, "body": text}})
    else:
        template_name = (getattr(settings, "WHATSAPP_SUPPORT_TEMPLATE_NAME", None) or "").strip()
        language = (getattr(settings, "WHATSAPP_SUPPORT_TEMPLATE_LANGUAGE", "en_US") or "en_US").strip()
        if not template_name:
            raise ChannelDeliveryError(
                "WhatsApp's 24-hour customer-service window has expired. Configure an approved support-reply template or ask the user to message again.",
                blocked=True,
            )
        if not re.fullmatch(r"[a-z0-9_]{1,512}", template_name):
            raise ChannelDeliveryError("The configured WhatsApp template name is invalid.", blocked=True)
        payload.update({
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language},
                "components": [{
                    "type": "body",
                    "parameters": [{"type": "text", "text": text}],
                }],
            },
        })
    result = _request_json(
        f"https://graph.facebook.com/{version}/{phone_number_id}/messages",
        payload,
        {"Authorization": f"Bearer {access_token}"},
    )
    messages = result.get("messages") or []
    if not messages or not isinstance(messages, list):
        raise ChannelDeliveryError("WhatsApp did not accept the message.", blocked=True)
    message_id = messages[0].get("id") if isinstance(messages[0], dict) else None
    if not message_id:
        raise ChannelDeliveryError("WhatsApp did not return a message identifier.", blocked=True)
    return str(message_id)


def _split_text(text: str, max_units: int = 3500) -> list[str]:
    """Split without dropping characters; count UTF-16 units for messaging APIs."""
    parts: list[str] = []
    remaining = text
    while remaining:
        units = 0
        cut = 0
        for index, character in enumerate(remaining):
            units += 2 if ord(character) > 0xFFFF else 1
            if units > max_units:
                break
            cut = index + 1
        if cut == len(remaining):
            parts.append(remaining)
            break
        if cut == 0:
            cut = 1
        split_at = max(remaining.rfind("\n", 0, cut), remaining.rfind(" ", 0, cut))
        if split_at >= max(1, cut - 300):
            cut = split_at + 1
        parts.append(remaining[:cut])
        remaining = remaining[cut:]
    return parts or [""]


def _deliver(link: SupportChannelLink, text: str, now: datetime) -> list[str]:
    pieces = _split_text(text)
    ids = []
    for piece in pieces:
        external_id = _telegram_send(link.external_chat_id, piece) if link.channel == "telegram" else _whatsapp_send(link, piece, now)
        if external_id:
            ids.append(external_id)
    return ids


def process_outbox(db: Session, *, limit: int = 100) -> dict[str, int]:
    safe_limit = max(1, min(int(limit), 500))
    attempted = sent = failed = blocked = 0
    for _ in range(safe_limit):
        now = datetime.now(timezone.utc)
        row = db.scalar(
            select(SupportChannelOutbox).where(or_(
                (SupportChannelOutbox.status == "pending") & (
                    SupportChannelOutbox.next_attempt_at.is_(None) |
                    (SupportChannelOutbox.next_attempt_at <= now)
                ),
                (SupportChannelOutbox.status == "sending") & (
                    SupportChannelOutbox.locked_until.is_(None) |
                    (SupportChannelOutbox.locked_until <= now)
                ),
            )).order_by(SupportChannelOutbox.created_at, SupportChannelOutbox.id)
              .limit(1).with_for_update(skip_locked=True)
        )
        if row is None:
            db.rollback()
            break
        link = db.get(SupportChannelLink, row.link_id)
        message = db.get(SupportTicketMessage, row.message_id)
        if link is None or message is None:
            row.status = "blocked"
            row.last_error = "The support channel or conversation message no longer exists."
            row.next_attempt_at = None
            row.locked_until = None
            db.commit()
            blocked += 1
            continue
        row.status = "sending"
        row.attempts += 1
        row.last_attempt_at = now
        row.locked_until = now + timedelta(minutes=2)
        row.next_attempt_at = None
        text = message.body
        outbox_id = row.id
        message_id = message.id
        link_id = link.id
        db.commit()

        attempted += 1
        error: ChannelDeliveryError | None = None
        provider_ids: list[str] = []
        try:
            if link.revoked_at is not None:
                raise ChannelDeliveryError("The user disconnected this channel.", blocked=True)
            provider_ids = _deliver(link, text, datetime.now(timezone.utc))
        except ChannelDeliveryError as exc:
            error = exc
        except Exception as exc:  # noqa: BLE001
            # Provider errors are deliberately not persisted verbatim; SDK/URL exceptions may contain secrets.
            error = ChannelDeliveryError(f"Unexpected delivery failure ({type(exc).__name__}).")

        current = db.get(SupportChannelOutbox, outbox_id)
        current_link = db.get(SupportChannelLink, link_id)
        current_message = db.get(SupportTicketMessage, message_id)
        if current is None:
            db.rollback()
            continue
        current.locked_until = None
        if error is None:
            current.status = "sent"
            current.sent_at = datetime.now(timezone.utc)
            current.last_error = None
            current.provider_message_ids = provider_ids
            if current_message is not None:
                current_message.provider = current.provider
            if current_link is not None:
                current_link.last_outbound_at = current.sent_at
            sent += 1
        elif error.blocked:
            current.status = "blocked"
            current.last_error = str(error)[:500]
            current.next_attempt_at = None
            blocked += 1
        elif current.attempts >= OUTBOX_MAX_ATTEMPTS:
            current.status = "failed"
            current.last_error = str(error)[:500]
            current.next_attempt_at = None
            failed += 1
        else:
            current.status = "pending"
            current.last_error = str(error)[:500]
            current.next_attempt_at = datetime.now(timezone.utc) + timedelta(
                seconds=min(1800, 60 * (2 ** max(0, current.attempts - 1)))
            )
            failed += 1
        db.commit()
    return {"attempted": attempted, "sent": sent, "failed": failed, "blocked": blocked}


def admin_channel_status(db: Session) -> dict[str, Any]:
    base = (settings.PUBLIC_BASE_URL or "").rstrip("/")
    webhook_base = base + (settings.API_V1_PREFIX or "/api/v1")
    providers = []
    for channel in SUPPORTED_CHANNELS:
        info = channel_config(channel)
        providers.append({
            "channel": channel,
            "configured": info["configured"],
            "missing_configuration": info["missing"],
            "webhook_url": f"{webhook_base}/support/webhooks/{channel}" if base else None,
        })
    counts = dict(db.execute(
        select(SupportChannelOutbox.status, func.count()).group_by(SupportChannelOutbox.status)
    ).all())
    recent = db.scalars(select(SupportChannelOutbox).where(
        SupportChannelOutbox.status.in_(("blocked", "failed")),
    ).order_by(SupportChannelOutbox.updated_at.desc(), SupportChannelOutbox.id.desc()).limit(10)).all()
    return {
        "providers": providers,
        "outbox_counts": {key: counts.get(key, 0) for key in ("pending", "sending", "sent", "failed", "blocked")},
        "recent_delivery_issues": [{
            "id": str(row.id),
            "provider": row.provider,
            "status": row.status,
            "attempts": row.attempts,
            "last_error": row.last_error,
            "created_at": row.created_at.isoformat(),
        } for row in recent],
    }


def retry_outbox(db: Session, *, outbox_id: UUID, admin: User) -> SupportChannelOutbox | None:
    row = db.scalar(select(SupportChannelOutbox).where(
        SupportChannelOutbox.id == outbox_id,
        SupportChannelOutbox.status.in_(("blocked", "failed")),
    ).with_for_update())
    if row is None:
        return None
    row.status = "pending"
    row.next_attempt_at = datetime.now(timezone.utc)
    row.locked_until = None
    row.last_error = None
    row.attempts = 0
    message = db.get(SupportTicketMessage, row.message_id)
    ticket = db.get(SupportTicket, message.ticket_id) if message else None
    if ticket:
        record_audit_log(
            db, organization_id=ticket.organization_id, user_id=admin.id,
            action="support_channel.delivery_retried", resource_type="support_channel_outbox",
            resource_id=row.id, new_value={"channel": row.provider},
        )
    db.commit()
    db.refresh(row)
    return row


def verify_telegram_secret(received: str | None) -> bool:
    expected = _secret("TELEGRAM_WEBHOOK_SECRET")
    return bool(expected and received and hmac.compare_digest(expected.encode("utf-8"), received.encode("utf-8")))


def verify_whatsapp_signature(body: bytes, received: str | None) -> bool:
    secret = _secret("WHATSAPP_APP_SECRET")
    if not secret or not received or not re.fullmatch(r"sha256=[0-9a-fA-F]{64}", received):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode("ascii"), received.lower().encode("ascii"))


def telegram_identity(message: dict[str, Any]) -> tuple[str, str | None, str | None] | None:
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    if chat.get("type") != "private" or chat.get("id") is None:
        return None
    chat_id = str(chat["id"])
    user_id = str(sender["id"]) if sender.get("id") is not None else chat_id
    name = " ".join(part for part in (sender.get("first_name"), sender.get("last_name")) if isinstance(part, str))
    return chat_id, user_id, name or None


def whatsapp_phone_is_configured(payload: dict[str, Any]) -> bool:
    expected = _secret("WHATSAPP_PHONE_NUMBER_ID")
    phone_id = str((payload.get("metadata") or {}).get("phone_number_id") or "")
    return bool(expected and phone_id == expected)


def send_telegram_notice(chat_id: str, text: str) -> None:
    _telegram_send(chat_id, text)


def send_whatsapp_notice(phone: str, text: str, now: datetime | None = None) -> None:
    """Send a one-off response to a just-received inbound message (inside the service window)."""
    from types import SimpleNamespace
    link = SimpleNamespace(
        channel="whatsapp",
        external_chat_id=phone,
        last_inbound_at=now or datetime.now(timezone.utc),
    )
    _whatsapp_send(link, text, now or datetime.now(timezone.utc))


def purge_expired_link_tokens(db: Session) -> int:
    now = datetime.now(timezone.utc)
    result = db.execute(delete(SupportChannelLinkToken).where(
        (SupportChannelLinkToken.expires_at <= now) |
        (SupportChannelLinkToken.consumed_at <= now - timedelta(days=30))
    ))
    db.commit()
    return int(result.rowcount or 0)
