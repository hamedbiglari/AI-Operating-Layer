"""Secure Telegram and WhatsApp adapters for the durable support-ticket inbox.

Provider credentials stay in server environment settings. The database stores only
one-time token hashes and non-secret account identifiers. Outbound support replies
are delivered from a retryable database outbox.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.support_channel import SupportChannelLink, SupportChannelLinkToken, SupportChannelOutbox
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.services import email_campaign_service
from app.services.audit import record_audit_log

SUPPORTED_CHANNELS = ("telegram", "whatsapp")
LINK_TOKEN_TTL_SECONDS = 600
WHATSAPP_FREEFORM_WINDOW = timedelta(hours=24)
OUTBOX_MAX_ATTEMPTS = 8
MAX_SUPPORT_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_PROVIDER_MEDIA_RESPONSE_BYTES = 1024 * 1024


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



class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new_url):
        return None


def _allowed_media_host(host: str, *, channel: str) -> bool:
    host = host.lower().rstrip(".")
    if channel == "telegram":
        return host == "api.telegram.org"
    return (
        host == "graph.facebook.com"
        or host == "lookaside.fbsbx.com"
        or host.endswith(".fbcdn.net")
    )


def _validate_media_url(url: str, *, channel: str) -> None:
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ChannelDeliveryError("The provider returned an invalid media URL.", blocked=True) from None
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
        or not _allowed_media_host(parsed.hostname, channel=channel)
    ):
        raise ChannelDeliveryError("The provider returned an untrusted media URL.", blocked=True)


def _download_provider_bytes(
    url: str, *, channel: str, headers: dict[str, str] | None = None,
    max_bytes: int = MAX_SUPPORT_ATTACHMENT_BYTES,
) -> tuple[bytes, str | None]:
    current_url = url
    request_headers = {"Accept": "*/*"}
    request_headers.update(headers or {})
    opener = urllib.request.build_opener(_NoRedirectHandler())
    for hop in range(4):
        _validate_media_url(current_url, channel=channel)
        request = urllib.request.Request(current_url, headers=request_headers, method="GET")
        try:
            response = opener.open(request, timeout=15)
        except urllib.error.HTTPError as exc:
            code = exc.code
            location = exc.headers.get("Location") if exc.headers else None
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
            if 300 <= code < 400 and location and hop < 3:
                current_url = urllib.parse.urljoin(current_url, location)
                _validate_media_url(current_url, channel=channel)
                continue
            if 300 <= code < 400:
                raise ChannelDeliveryError("The provider media redirect was rejected.", blocked=True) from None
            raise ChannelDeliveryError(
                f"The provider media request failed (HTTP {code}).",
                blocked=(code < 500 and code != 429),
            ) from None
        except (urllib.error.URLError, TimeoutError):
            raise ChannelDeliveryError("The provider media service is temporarily unreachable.") from None
        try:
            _validate_media_url(response.geturl(), channel=channel)
            declared = response.headers.get("Content-Length")
            if declared:
                try:
                    if int(declared) > max_bytes:
                        raise ChannelDeliveryError("The attachment exceeds the 5 MiB limit.", blocked=True)
                except ValueError:
                    raise ChannelDeliveryError("The provider returned an invalid media size.", blocked=True) from None
            data = response.read(max_bytes + 1)
            content_type = response.headers.get_content_type() if response.headers else None
        except ChannelDeliveryError:
            raise
        except (OSError, TimeoutError):
            raise ChannelDeliveryError("The provider media download was interrupted.") from None
        finally:
            response.close()
        if len(data) > max_bytes:
            raise ChannelDeliveryError("The attachment exceeds the 5 MiB limit.", blocked=True)
        if not data:
            raise ChannelDeliveryError("The provider returned an empty attachment.", blocked=True)
        return data, content_type
    raise ChannelDeliveryError("The provider media redirect limit was exceeded.", blocked=True)


def _provider_get_json(url: str, *, channel: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    raw, _ = _download_provider_bytes(
        url, channel=channel, headers={"Accept": "application/json", **(headers or {})},
        max_bytes=MAX_PROVIDER_MEDIA_RESPONSE_BYTES,
    )
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ChannelDeliveryError("The provider returned invalid media metadata.", blocked=True) from None
    if not isinstance(data, dict):
        raise ChannelDeliveryError("The provider returned invalid media metadata.", blocked=True)
    return data


def _safe_media_content_type(value: str | None) -> str:
    candidate = (value or "").split(";", 1)[0].strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}", candidate):
        return "application/octet-stream"
    return candidate


def _safe_media_filename(value: str | None, fallback: str) -> str:
    name = (value or fallback).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ord(ch) >= 32).strip()
    return name[:255] or fallback


def _validate_reported_media_size(value: object) -> None:
    if value is None:
        return
    try:
        size = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ChannelDeliveryError("The provider returned an invalid media size.", blocked=True) from None
    if size < 1:
        raise ChannelDeliveryError("The provider returned an invalid media size.", blocked=True)
    if size > MAX_SUPPORT_ATTACHMENT_BYTES:
        raise ChannelDeliveryError("The attachment exceeds the 5 MiB limit.", blocked=True)


def _media_hash_matches(value: str | None, data: bytes) -> bool:
    if not value:
        return True
    digest = hashlib.sha256(data).digest()
    candidates = {
        digest.hex(),
        base64.b64encode(digest).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii").rstrip("="),
    }
    return value.strip() in candidates


def telegram_media_reference(message: dict[str, Any]) -> dict[str, Any] | None:
    message_id = str(message.get("message_id") or "file")
    for kind in ("document", "photo", "video", "audio", "voice", "animation"):
        raw = message.get(kind)
        if kind == "photo" and isinstance(raw, list):
            raw = max(raw, key=lambda item: int(item.get("file_size") or 0)) if raw else None
        if not isinstance(raw, dict) or not raw.get("file_id"):
            continue
        file_path = raw.get("file_name")
        guessed = mimetypes.guess_type(str(file_path or ""))[0]
        defaults = {
            "photo": ("image/jpeg", f"telegram-photo-{message_id}.jpg"),
            "video": ("video/mp4", f"telegram-video-{message_id}.mp4"),
            "audio": ("audio/mpeg", f"telegram-audio-{message_id}.mp3"),
            "voice": ("audio/ogg", f"telegram-voice-{message_id}.ogg"),
            "animation": ("image/gif", f"telegram-animation-{message_id}.gif"),
        }
        default_type, default_name = defaults.get(kind, ("application/octet-stream", f"telegram-file-{message_id}"))
        return {
            "kind": kind,
            "file_id": str(raw["file_id"]),
            "filename": _safe_media_filename(raw.get("file_name"), default_name),
            "content_type": _safe_media_content_type(raw.get("mime_type") or guessed or default_type),
        }
    return None


def download_telegram_media(message: dict[str, Any]) -> dict[str, Any] | None:
    reference = telegram_media_reference(message)
    if reference is None:
        return None
    token = _secret("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ChannelDeliveryError("Telegram support is not configured.", blocked=True)
    metadata_url = (
        f"https://api.telegram.org/bot{token}/getFile?"
        + urllib.parse.urlencode({"file_id": reference["file_id"]})
    )
    metadata = _provider_get_json(metadata_url, channel="telegram")
    if metadata.get("ok") is not True or not isinstance(metadata.get("result"), dict):
        raise ChannelDeliveryError("Telegram did not provide the requested file.", blocked=True)
    result = metadata["result"]
    _validate_reported_media_size(result.get("file_size"))
    file_path = result.get("file_path")
    if (
        not isinstance(file_path, str)
        or not re.fullmatch(r"[A-Za-z0-9_./-]{1,512}", file_path)
        or any(part in (".", "..") for part in file_path.split("/"))
    ):
        raise ChannelDeliveryError("Telegram returned an invalid file path.", blocked=True)
    encoded_path = urllib.parse.quote(file_path, safe="/_-")
    file_url = f"https://api.telegram.org/file/bot{token}/{encoded_path}"
    data, response_type = _download_provider_bytes(file_url, channel="telegram")
    content_type = _safe_media_content_type(reference["content_type"])
    if content_type == "application/octet-stream" and response_type:
        content_type = _safe_media_content_type(response_type)
    filename = reference["filename"]
    if filename.startswith("telegram-file-"):
        filename = _safe_media_filename(file_path.rsplit("/", 1)[-1], filename)
    return {"data": data, "filename": filename, "content_type": content_type}


def whatsapp_media_reference(message: dict[str, Any]) -> dict[str, Any] | None:
    kind = message.get("type")
    if kind not in ("image", "document", "video", "audio"):
        return None
    media = message.get(kind)
    if not isinstance(media, dict) or not media.get("id"):
        return None
    fallback_ext = {"image": ".jpg", "video": ".mp4", "audio": ".ogg", "document": ""}[kind]
    filename = media.get("filename") or f"whatsapp-{kind}-{str(media.get('id'))[:24]}{fallback_ext}"
    return {
        "kind": kind,
        "media_id": str(media["id"]),
        "filename": _safe_media_filename(filename, f"whatsapp-{kind}"),
        "content_type": _safe_media_content_type(media.get("mime_type")),
        "sha256": str(media.get("sha256") or ""),
    }


def download_whatsapp_media(message: dict[str, Any]) -> dict[str, Any] | None:
    reference = whatsapp_media_reference(message)
    if reference is None:
        return None
    version = (getattr(settings, "WHATSAPP_GRAPH_API_VERSION", "v27.0") or "v27.0").strip()
    if not re.fullmatch(r"v\d+\.\d+", version):
        raise ChannelDeliveryError("WhatsApp Graph API version is invalid.", blocked=True)
    phone_id = _secret("WHATSAPP_PHONE_NUMBER_ID")
    access_token = _secret("WHATSAPP_ACCESS_TOKEN")
    if not phone_id or not access_token:
        raise ChannelDeliveryError("WhatsApp support is not configured.", blocked=True)
    metadata_url = (
        f"https://graph.facebook.com/{version}/{urllib.parse.quote(reference['media_id'], safe='')}"
        f"?{urllib.parse.urlencode({'phone_number_id': phone_id})}"
    )
    metadata = _provider_get_json(
        metadata_url, channel="whatsapp",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    media_url = metadata.get("url")
    if not isinstance(media_url, str):
        raise ChannelDeliveryError("WhatsApp did not provide the requested file URL.", blocked=True)
    _validate_reported_media_size(metadata.get("file_size"))
    try:
        data, response_type = _download_provider_bytes(
            media_url, channel="whatsapp",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except ChannelDeliveryError as exc:
        if "(HTTP 404)" not in str(exc):
            raise
        # Meta recommends refreshing the short-lived URL once after a 404.
        metadata = _provider_get_json(
            metadata_url, channel="whatsapp",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        media_url = metadata.get("url")
        if not isinstance(media_url, str):
            raise ChannelDeliveryError("WhatsApp did not provide a refreshed media URL.", blocked=True) from None
        _validate_reported_media_size(metadata.get("file_size"))
        data, response_type = _download_provider_bytes(
            media_url, channel="whatsapp",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    reported_hash = reference["sha256"] or str(metadata.get("sha256") or "")
    if not _media_hash_matches(reported_hash, data):
        raise ChannelDeliveryError("WhatsApp media integrity verification failed.", blocked=True)
    content_type = _safe_media_content_type(
        metadata.get("mime_type") or reference["content_type"]
    )
    if content_type == "application/octet-stream" and response_type:
        content_type = _safe_media_content_type(response_type)
    filename = _safe_media_filename(metadata.get("filename") or reference["filename"], reference["filename"])
    return {"data": data, "filename": filename, "content_type": content_type}


def has_active_channel_link(db: Session, *, channel: str, external_chat_id: str) -> bool:
    return db.scalar(select(SupportChannelLink.id).where(
        SupportChannelLink.channel == channel,
        SupportChannelLink.external_chat_id == external_chat_id,
        SupportChannelLink.revoked_at.is_(None),
    )) is not None


def inbound_message_exists(db: Session, *, channel: str, external_message_id: str) -> bool:
    return db.scalar(select(SupportTicketMessage.id).where(
        SupportTicketMessage.provider == channel,
        SupportTicketMessage.external_message_id == external_message_id,
    )) is not None


def discard_inbound_attachment(cleanup: dict[str, str] | None) -> None:
    if not cleanup:
        return
    try:
        from app.services.support_attachment_storage import get_support_attachment_store

        get_support_attachment_store().delete(
            organization_id=UUID(cleanup["organization_id"]),
            owner_user_id=UUID(cleanup["owner_user_id"]),
            attachment_id=UUID(cleanup["attachment_id"]),
        )
    except (KeyError, ValueError, OSError, PermissionError):
        return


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
        body = message.get("caption")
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
    attachment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if channel not in SUPPORTED_CHANNELS:
        raise ValueError("Unsupported support channel.")
    event_at = now or datetime.now(timezone.utc)
    received_at = received_at or datetime.now(timezone.utc)
    text = (text or "").strip()
    if not text and not attachment:
        return {"state": "empty"}
    if len(text) > 8000:
        return {"state": "too_long"}
    if attachment:
        data = attachment.get("data")
        if not isinstance(data, bytes) or not data:
            return {"state": "invalid_attachment"}
        if len(data) > MAX_SUPPORT_ATTACHMENT_BYTES:
            return {"state": "attachment_too_large"}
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

    ticket = _get_or_create_ticket(db, link, user, text or "Support attachment", received_at)
    message_body = text or f"Attachment received: {attachment.get('filename', 'file')}"
    row = SupportTicketMessage(
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        author_user_id=user.id,
        author_kind="user",
        source=channel,
        body=message_body,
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
    cleanup = None
    if attachment:
        attachment_id = uuid4()
        try:
            from app.services.support_attachment_storage import get_support_attachment_store

            store = get_support_attachment_store()
            store.put(
                organization_id=ticket.organization_id,
                owner_user_id=ticket.user_id,
                attachment_id=attachment_id,
                data=attachment["data"],
            )
            item = SupportTicketAttachment(
                id=attachment_id,
                organization_id=ticket.organization_id,
                ticket_id=ticket.id,
                message_id=row.id,
                uploaded_by_user_id=user.id,
                filename=_safe_media_filename(attachment.get("filename"), "attachment"),
                content_type=_safe_media_content_type(attachment.get("content_type")),
                byte_size=len(attachment["data"]),
                sha256=hashlib.sha256(attachment["data"]).hexdigest(),
                expires_at=None,
            )
            db.add(item)
            db.flush()
            cleanup = {
                "organization_id": str(ticket.organization_id),
                "owner_user_id": str(ticket.user_id),
                "attachment_id": str(attachment_id),
            }
        except Exception:
            try:
                from app.services.support_attachment_storage import get_support_attachment_store

                get_support_attachment_store().delete(
                    organization_id=ticket.organization_id,
                    owner_user_id=ticket.user_id,
                    attachment_id=attachment_id,
                )
            except (OSError, PermissionError, ValueError):
                pass
            raise
    try:
        email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
        record_audit_log(
            db, organization_id=ticket.organization_id, user_id=user.id,
            action="support_channel.message_received", resource_type="support_ticket",
            resource_id=ticket.id, new_value={
                "channel": channel, "provider_message_id": external_message_id,
                "attachment_count": 1 if attachment else 0,
            },
        )
    except Exception:
        discard_inbound_attachment(cleanup)
        raise
    result = {
        "state": "received", "ticket_id": str(ticket.id), "message_id": str(row.id),
        "user_id": str(user.id),
    }
    if cleanup:
        result["attachment_cleanup"] = cleanup
    return result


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
        with urllib.request.build_opener(_NoRedirectHandler()).open(req, timeout=12) as response:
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



def _multipart_body(
    fields: dict[str, str], *, file_field: str, filename: str,
    content_type: str, data: bytes,
) -> tuple[bytes, str]:
    boundary = "aiol-" + secrets.token_hex(18)
    chunks: list[bytes] = []
    for key, value in fields.items():
        safe_key = re.sub(r"[^A-Za-z0-9_-]", "", key)
        if not safe_key or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ChannelDeliveryError("The multipart request contains an invalid form field.", blocked=True)
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{safe_key}\"\r\n\r\n"
            f"{value}\r\n".encode("utf-8")
        )
    safe_name = _safe_media_filename(filename, "attachment")
    ascii_name = safe_name.encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9._-]", "_", ascii_name)[:100] or "attachment"
    encoded_name = urllib.parse.quote(safe_name, safe="")
    chunks.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
            f"filename=\"{ascii_name}\"; filename*=UTF-8''{encoded_name}\r\n"
            f"Content-Type: {_safe_media_content_type(content_type)}\r\n\r\n"
        ).encode("ascii")
    )
    chunks.extend([data, f"\r\n--{boundary}--\r\n".encode("ascii")])
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _request_multipart_json(
    url: str, *, fields: dict[str, str], file_field: str,
    filename: str, content_type: str, data: bytes,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    body, media_type = _multipart_body(
        fields, file_field=file_field, filename=filename,
        content_type=content_type, data=data,
    )
    request_headers = {"Content-Type": media_type, "Accept": "application/json"}
    request_headers.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=request_headers, method="POST")
    try:
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(req, timeout=20) as response:
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ChannelDeliveryError("The provider returned an oversized response.", blocked=True)
            result = json.loads(raw.decode("utf-8"))
            if not isinstance(result, dict):
                raise ChannelDeliveryError("The provider returned an invalid response.", blocked=True)
            return result
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            exc.close()
        except Exception:  # noqa: BLE001
            pass
        raise ChannelDeliveryError(
            f"The provider rejected the attachment (HTTP {code}).",
            blocked=(code < 500 and code != 429),
        ) from None
    except urllib.error.URLError:
        raise ChannelDeliveryError("The provider is temporarily unreachable.") from None
    except TimeoutError:
        raise ChannelDeliveryError("The provider request timed out.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ChannelDeliveryError("The provider returned an invalid response.", blocked=True) from None


def _telegram_send_document(chat_id: str, attachment: dict[str, Any]) -> str:
    _require_configured("telegram")
    token = _secret("TELEGRAM_BOT_TOKEN")
    result = _request_multipart_json(
        f"https://api.telegram.org/bot{token}/sendDocument",
        fields={"chat_id": chat_id},
        file_field="document",
        filename=attachment["filename"],
        content_type=attachment["content_type"],
        data=attachment["data"],
    )
    if result.get("ok") is not True:
        raise ChannelDeliveryError("Telegram did not accept the attachment.", blocked=True)
    message_id = (result.get("result") or {}).get("message_id")
    if message_id is None:
        raise ChannelDeliveryError("Telegram did not return an attachment message identifier.", blocked=True)
    return str(message_id)


def _whatsapp_media_type(content_type: str) -> str:
    if content_type in ("image/jpeg", "image/png"):
        return "image"
    if content_type == "video/mp4":
        return "video"
    if content_type in ("audio/aac", "audio/amr", "audio/mpeg", "audio/mp4", "audio/ogg"):
        return "audio"
    return "document"


def _whatsapp_service_window_open(link: SupportChannelLink, now: datetime) -> bool:
    last_inbound = link.last_inbound_at
    if last_inbound is not None and last_inbound.tzinfo is None:
        last_inbound = last_inbound.replace(tzinfo=timezone.utc)
    return last_inbound is not None and now - last_inbound <= WHATSAPP_FREEFORM_WINDOW


def _whatsapp_send_media(
    link: SupportChannelLink, attachment: dict[str, Any], now: datetime,
    caption: str | None = None,
) -> str:
    _require_configured("whatsapp")
    if not _whatsapp_service_window_open(link, now):
        raise ChannelDeliveryError(
            "WhatsApp media replies require an active 24-hour customer-service window. Ask the user to message again.",
            blocked=True,
        )
    version = (getattr(settings, "WHATSAPP_GRAPH_API_VERSION", "v27.0") or "v27.0").strip()
    if not re.fullmatch(r"v\d+\.\d+", version):
        raise ChannelDeliveryError("WhatsApp Graph API version is invalid.", blocked=True)
    phone_number_id = _secret("WHATSAPP_PHONE_NUMBER_ID")
    access_token = _secret("WHATSAPP_ACCESS_TOKEN")
    mime = _safe_media_content_type(attachment["content_type"])
    upload = _request_multipart_json(
        f"https://graph.facebook.com/{version}/{phone_number_id}/media",
        fields={"messaging_product": "whatsapp", "type": mime},
        file_field="file",
        filename=attachment["filename"],
        content_type=mime,
        data=attachment["data"],
        headers={"Authorization": f"Bearer {access_token}"},
    )
    media_id = upload.get("id")
    if not isinstance(media_id, str) or not media_id:
        raise ChannelDeliveryError("WhatsApp did not return an uploaded media identifier.", blocked=True)
    media_type = _whatsapp_media_type(mime)
    media: dict[str, Any] = {"id": media_id}
    if media_type == "document":
        media["filename"] = attachment["filename"]
    if media_type in ("image", "video", "document") and caption:
        media["caption"] = caption
    payload = {
        "messaging_product": "whatsapp",
        "to": link.external_chat_id,
        "type": media_type,
        media_type: media,
    }
    result = _request_json(
        f"https://graph.facebook.com/{version}/{phone_number_id}/messages",
        payload,
        {"Authorization": f"Bearer {access_token}"},
    )
    messages = result.get("messages") or []
    message_id = messages[0].get("id") if messages and isinstance(messages[0], dict) else None
    if not message_id:
        raise ChannelDeliveryError("WhatsApp did not accept the media message.", blocked=True)
    return str(message_id)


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
    within_window = _whatsapp_service_window_open(link, now)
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


def _deliver(
    link: SupportChannelLink, text: str, now: datetime,
    attachments: list[dict[str, Any]] | None = None,
) -> list[str]:
    text = text if isinstance(text, str) else ""
    attachments = attachments or []
    if not text.strip() and not attachments:
        raise ChannelDeliveryError("The support reply has no text or attachment.", blocked=True)
    ids: list[str] = []
    if link.channel == "telegram":
        if text.strip():
            for piece in _split_text(text):
                ids.append(_telegram_send(link.external_chat_id, piece))
        for attachment in attachments:
            ids.append(_telegram_send_document(link.external_chat_id, attachment))
        return ids

    if attachments and not _whatsapp_service_window_open(link, now):
        raise ChannelDeliveryError(
            "WhatsApp media replies require an active 24-hour customer-service window. Ask the user to message again.",
            blocked=True,
        )
    caption = text.strip() if text.strip() and len(text.encode("utf-16-le")) // 2 <= 900 else None
    if text.strip() and (not attachments or caption is None or _whatsapp_media_type(
        _safe_media_content_type(attachments[0]["content_type"])
    ) == "audio"):
        for piece in _split_text(text):
            ids.append(_whatsapp_send(link, piece, now))
        caption = None
    for index, attachment in enumerate(attachments):
        ids.append(_whatsapp_send_media(
            link, attachment, now, caption=caption if index == 0 else None,
        ))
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
        ticket = db.get(SupportTicket, message.ticket_id)
        if ticket is None or ticket.organization_id != message.organization_id:
            row.status = "blocked"
            row.last_error = "The support ticket owner could not be verified."
            row.next_attempt_at = None
            row.locked_until = None
            db.commit()
            blocked += 1
            continue
        attachment_descriptors = [{
            "id": item.id,
            "filename": item.filename,
            "content_type": item.content_type,
            "byte_size": item.byte_size,
            "sha256": item.sha256,
        } for item in list(message.attachments)]
        if len(attachment_descriptors) > 5:
            row.status = "blocked"
            row.last_error = "A channel reply may include at most five attachments."
            row.next_attempt_at = None
            row.locked_until = None
            db.commit()
            blocked += 1
            continue
        attachment_owner = {
            "organization_id": ticket.organization_id,
            "user_id": ticket.user_id,
        }
        outbox_id = row.id
        message_id = message.id
        link_id = link.id
        ticket_id = ticket.id
        db.commit()

        attempted += 1
        error: ChannelDeliveryError | None = None
        provider_ids: list[str] = []
        try:
            if link.revoked_at is not None:
                raise ChannelDeliveryError("The user disconnected this channel.", blocked=True)
            attachments: list[dict[str, Any]] = []
            if attachment_descriptors:
                from app.services.support_attachment_storage import get_support_attachment_store

                store = get_support_attachment_store()
                for descriptor in attachment_descriptors:
                    if not isinstance(descriptor["id"], UUID):
                        raise ChannelDeliveryError("The support attachment identifier is invalid.", blocked=True)
                    try:
                        data = store.get(
                            organization_id=attachment_owner["organization_id"],
                            owner_user_id=attachment_owner["user_id"],
                            attachment_id=descriptor["id"],
                        )
                    except (FileNotFoundError, PermissionError, OSError, ValueError):
                        raise ChannelDeliveryError("A support attachment is unavailable.", blocked=True) from None
                    if (
                        len(data) != descriptor["byte_size"]
                        or len(data) > MAX_SUPPORT_ATTACHMENT_BYTES
                        or hashlib.sha256(data).hexdigest() != descriptor["sha256"]
                    ):
                        raise ChannelDeliveryError("A support attachment failed integrity verification.", blocked=True)
                    attachments.append({
                        "filename": _safe_media_filename(descriptor["filename"], "attachment"),
                        "content_type": _safe_media_content_type(descriptor["content_type"]),
                        "data": data,
                    })
            # Re-check durable state as close as possible to the external send. A ticket may
            # have been deleted, or its owner may have disconnected the channel, while a
            # worker was loading attachments. Do not send a stale snapshot in that case.
            db.expire_all()
            current = db.get(SupportChannelOutbox, outbox_id)
            current_link = db.get(SupportChannelLink, link_id)
            current_message = db.get(SupportTicketMessage, message_id)
            current_ticket = db.get(SupportTicket, ticket_id)
            if (
                current is None
                or current.status != "sending"
                or current_link is None
                or current_link.revoked_at is not None
                or current_message is None
                or current_ticket is None
                or current_ticket.organization_id != attachment_owner["organization_id"]
                or current_ticket.user_id != attachment_owner["user_id"]
            ):
                if current is not None and current.status == "sending":
                    current.status = "blocked"
                    current.last_error = "The support conversation or channel link changed before delivery."
                    current.next_attempt_at = None
                    current.locked_until = None
                    db.commit()
                else:
                    db.rollback()
                blocked += 1
                continue
            provider_ids = _deliver(link, text, datetime.now(timezone.utc), attachments)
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
