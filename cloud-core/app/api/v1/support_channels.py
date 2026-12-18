"""Public provider webhooks and authenticated support-channel account controls."""
from __future__ import annotations

import asyncio
import hmac
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.security.dependencies import get_current_user, require_platform_admin
from app.services import support_channel_service as channels

router = APIRouter(tags=["support channels"])


def _require_channel(channel: str) -> None:
    if channel not in channels.SUPPORTED_CHANNELS:
        raise HTTPException(404, "Unsupported messaging channel.")


def _provider_event_time(value: object) -> datetime:
    now = datetime.now(timezone.utc)
    try:
        timestamp = float(value)
        result = datetime.fromtimestamp(timestamp, timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return now
    # Ignore provider timestamps implausibly in the future; retain old signed events
    # so retries cannot restart WhatsApp's customer-service window.
    return now if result > now.replace(microsecond=0) + timedelta(minutes=5) else result


def _safe_notice(channel: str, recipient: str, text: str, *, now: datetime | None = None) -> None:
    try:
        if channel == "telegram":
            channels.send_telegram_notice(recipient, text)
        else:
            channels.send_whatsapp_notice(recipient, text, now=now)
    except Exception:  # noqa: BLE001
        # The provider retries inbound updates; their durable state is already committed.
        # A failed courtesy notice must never create duplicate support messages.
        return


def _bilingual_link_hint() -> str:
    return (
        "To connect support, create a fresh link in your AIOL dashboard and open it here.\n"
        "برای اتصال پشتیبانی، از داشبورد AIOL یک پیوند تازه بسازید و آن را از همین‌جا باز کنید."
    )


@router.get("/support/channels")
def user_channels(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return channels.list_user_channels(db, user)


@router.post("/support/channels/{channel}/link", status_code=201)
def create_channel_link(channel: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_channel(channel)
    try:
        return channels.create_link(db, user, channel)
    except channels.ChannelNotConfigured as exc:
        raise HTTPException(503, str(exc)) from None
    except channels.ChannelPairingError as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("/support/channels/{channel}", status_code=204)
def unlink_channel(channel: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_channel(channel)
    channels.unlink(db, user, channel)
    return Response(status_code=204)


@router.get("/admin/support/channels/status")
def admin_channels(actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return channels.admin_channel_status(db)


@router.post("/admin/support/channels/outbox/{outbox_id}/retry")
def retry_delivery(
    outbox_id: UUID,
    actor: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    row = channels.retry_outbox(db, outbox_id=outbox_id, admin=actor)
    if row is None:
        raise HTTPException(404, "A failed or blocked delivery was not found.")
    return {"id": str(row.id), "status": row.status, "provider": row.provider}


@router.post("/support/webhooks/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    config = channels.channel_config("telegram")
    if not config["configured"]:
        raise HTTPException(503, "Telegram support is not configured.")
    if not channels.verify_telegram_secret(x_telegram_bot_api_secret_token):
        raise HTTPException(401, "Invalid Telegram webhook secret.")
    try:
        update = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Invalid Telegram update.") from None
    if not isinstance(update, dict):
        raise HTTPException(400, "Invalid Telegram update.")
    message = update.get("message")
    if not isinstance(message, dict):
        return {"ok": True}
    identity = channels.telegram_identity(message)
    if identity is None:
        return {"ok": True}
    chat_id, user_id, display_name = identity
    text = channels._extract_telegram_text(message)
    media_reference = channels.telegram_media_reference(message)
    if text is None and media_reference is None:
        if any(key in message for key in (
            "sticker", "contact", "location", "venue", "poll", "animation", "video_note",
        )):
            _safe_notice(
                "telegram", chat_id,
                "This attachment type is not supported here. Please use the AIOL support dashboard.\n"
                "این نوع پیوست در این مسیر پشتیبانی نمی‌شود. لطفاً از داشبورد پشتیبانی AIOL استفاده کنید.",
            )
        return {"ok": True}

    start = re.fullmatch(r"/start(?:@\w+)?(?:\s+([A-Za-z0-9_-]{1,64}))?", text or "")
    if start and media_reference is None:
        raw = start.group(1)
        if not raw:
            _safe_notice("telegram", chat_id, _bilingual_link_hint())
            return {"ok": True}
        try:
            paired = channels.consume_link_token(
                db, channel="telegram", raw_token=raw, external_chat_id=chat_id,
                external_user_id=user_id, display_name=display_name,
            )
            if paired is None:
                db.rollback()
                _safe_notice("telegram", chat_id, _bilingual_link_hint())
                return {"ok": True}
            link, created = paired
            db.commit()
            if created:
                _safe_notice(
                    "telegram", chat_id,
                    "Your AIOL support account is connected. Messages and supported files here will appear in the same support history as your dashboard.\n"
                    "حساب پشتیبانی AIOL متصل شد. پیام‌ها و فایل‌های پشتیبانی‌شده در همان تاریخچهٔ داشبورد ثبت می‌شوند.",
                )
        except IntegrityError:
            db.rollback()
            _safe_notice("telegram", chat_id, _bilingual_link_hint())
        return {"ok": True}

    provider_message_id = str(message.get("message_id") or "")
    if not provider_message_id:
        return {"ok": True}
    external_message_id = f"{chat_id}:{provider_message_id}"
    event_at = _provider_event_time(message.get("date"))
    if channels.inbound_message_exists(
        db, channel="telegram", external_message_id=external_message_id,
    ):
        return {"ok": True}
    if media_reference and not channels.has_active_channel_link(
        db, channel="telegram", external_chat_id=chat_id,
    ):
        _safe_notice("telegram", chat_id, _bilingual_link_hint())
        return {"ok": True}

    attachment = None
    if media_reference:
        try:
            attachment = await asyncio.to_thread(channels.download_telegram_media, message)
        except channels.ChannelDeliveryError as exc:
            if exc.blocked:
                channels.record_inbound_activity(
                    db, channel="telegram", external_chat_id=chat_id, event_at=event_at,
                )
                db.commit()
                _safe_notice(
                    "telegram", chat_id,
                    "I couldn't accept that file. Files must be 5 MiB or smaller; please use the AIOL dashboard for this upload.\n"
                    "این فایل پذیرفته نشد. حجم هر فایل باید حداکثر ۵ مگابایت باشد؛ برای بارگذاری از داشبورد AIOL استفاده کنید.",
                )
                return {"ok": True}
            db.rollback()
            raise HTTPException(503, "Telegram media download is temporarily unavailable; retry the webhook.") from None

    result: dict = {}
    try:
        result = channels.ingest_text_message(
            db, channel="telegram", external_chat_id=chat_id, external_user_id=user_id,
            external_message_id=external_message_id, text=text or "",
            display_name=display_name, now=event_at, attachment=attachment,
        )
        db.commit()
    except IntegrityError:
        channels.discard_inbound_attachment(result.get("attachment_cleanup"))
        db.rollback()
        result = {"state": "duplicate"}
    except channels.ChannelDeliveryError:
        channels.discard_inbound_attachment(result.get("attachment_cleanup"))
        db.rollback()
        raise HTTPException(503, "Private support attachment storage is temporarily unavailable; retry the webhook.") from None
    except Exception:
        channels.discard_inbound_attachment(result.get("attachment_cleanup"))
        db.rollback()
        raise
    if result["state"] == "unlinked":
        _safe_notice("telegram", chat_id, _bilingual_link_hint())
    elif result["state"] == "too_long":
        _safe_notice("telegram", chat_id, "Please keep each message under 8,000 characters.\nلطفاً هر پیام را کوتاه‌تر از ۸۰۰۰ نویسه ارسال کنید.")
    elif result["state"] in ("attachment_too_large", "invalid_attachment"):
        _safe_notice(
            "telegram", chat_id,
            "I couldn't accept that file. Files must be 5 MiB or smaller; please use the AIOL dashboard for this upload.\n"
            "این فایل پذیرفته نشد. حجم هر فایل باید حداکثر ۵ مگابایت باشد؛ برای بارگذاری از داشبورد AIOL استفاده کنید.",
        )
    return {"ok": True}


@router.get("/support/webhooks/whatsapp")
def verify_whatsapp_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    expected = channels._secret("WHATSAPP_VERIFY_TOKEN")
    if not expected:
        raise HTTPException(503, "WhatsApp webhook verification is not configured.")
    if mode != "subscribe" or not verify_token or not hmac.compare_digest(expected.encode("utf-8"), verify_token.encode("utf-8")):
        raise HTTPException(403, "WhatsApp webhook verification failed.")
    return Response(content=challenge or "", media_type="text/plain")


def _whatsapp_text(message: dict) -> str | None:
    kind = message.get("type")
    if kind == "text":
        return ((message.get("text") or {}).get("body") or "").strip()
    if kind in ("image", "document", "video"):
        return ((message.get(kind) or {}).get("caption") or "").strip()
    if kind == "interactive":
        interactive = message.get("interactive") or {}
        button = interactive.get("button_reply") or interactive.get("list_reply") or {}
        return (button.get("title") or button.get("id") or "").strip() or None
    if kind == "button":
        button = message.get("button") or {}
        return (button.get("text") or button.get("payload") or "").strip() or None
    return None


@router.post("/support/webhooks/whatsapp")
async def whatsapp_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    db: Session = Depends(get_db),
):
    config = channels.channel_config("whatsapp")
    if not config["configured"]:
        raise HTTPException(503, "WhatsApp support is not configured.")
    body = await request.body()
    if not channels.verify_whatsapp_signature(body, x_hub_signature_256):
        raise HTTPException(401, "Invalid WhatsApp webhook signature.")
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid WhatsApp webhook payload.") from None
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return {"accepted": 0}
    accepted = 0
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict):
                continue
            value = change.get("value") or {}
            if not channels.whatsapp_phone_is_configured(value):
                continue
            contacts = {
                str(contact.get("wa_id")): ((contact.get("profile") or {}).get("name"))
                for contact in (value.get("contacts") or [])
                if isinstance(contact, dict) and contact.get("wa_id")
            }
            for message in value.get("messages") or []:
                if not isinstance(message, dict):
                    continue
                sender = str(message.get("from") or "")
                provider_message_id = str(message.get("id") or "")
                if not sender or not provider_message_id:
                    continue
                event_at = _provider_event_time(message.get("timestamp"))
                text = _whatsapp_text(message)
                media_reference = channels.whatsapp_media_reference(message)
                if channels.inbound_message_exists(
                    db, channel="whatsapp", external_message_id=provider_message_id,
                ):
                    accepted += 1
                    continue
                if text is None and media_reference is None:
                    link = channels.record_inbound_activity(
                        db, channel="whatsapp", external_chat_id=sender, event_at=event_at,
                    )
                    db.commit()
                    if link is not None:
                        _safe_notice(
                            "whatsapp", sender,
                            "This message type isn't supported here. Please use the AIOL support dashboard for files.\n"
                            "این نوع پیام در این مسیر پشتیبانی نمی‌شود. برای فایل‌ها از داشبورد پشتیبانی AIOL استفاده کنید.",
                            now=event_at,
                        )
                    accepted += 1
                    continue
                connect = re.fullmatch(r"AIOL\s+CONNECT\s+([A-Za-z0-9_-]{1,64})", text or "", flags=re.IGNORECASE)
                if connect and media_reference is None:
                    try:
                        paired = channels.consume_link_token(
                            db, channel="whatsapp", raw_token=connect.group(1),
                            external_chat_id=sender, external_user_id=sender,
                            display_name=contacts.get(sender), now=event_at,
                        )
                        if paired is None:
                            db.rollback()
                            _safe_notice("whatsapp", sender, _bilingual_link_hint(), now=event_at)
                        else:
                            link, created = paired
                            db.commit()
                            if created:
                                _safe_notice(
                                    "whatsapp", sender,
                                    "Your AIOL support account is connected. Messages and supported files here will appear in the same support history as your dashboard.\n"
                                    "حساب پشتیبانی AIOL متصل شد. پیام‌ها و فایل‌های پشتیبانی‌شده در همان تاریخچهٔ داشبورد ثبت می‌شوند.",
                                    now=event_at,
                                )
                    except IntegrityError:
                        db.rollback()
                        _safe_notice("whatsapp", sender, _bilingual_link_hint(), now=event_at)
                    accepted += 1
                    continue
                if media_reference and not channels.has_active_channel_link(
                    db, channel="whatsapp", external_chat_id=sender,
                ):
                    _safe_notice("whatsapp", sender, _bilingual_link_hint(), now=event_at)
                    accepted += 1
                    continue

                attachment = None
                if media_reference:
                    try:
                        attachment = await asyncio.to_thread(channels.download_whatsapp_media, message)
                    except channels.ChannelDeliveryError as exc:
                        if exc.blocked:
                            channels.record_inbound_activity(
                                db, channel="whatsapp", external_chat_id=sender, event_at=event_at,
                            )
                            db.commit()
                            _safe_notice(
                                "whatsapp", sender,
                                "I couldn't accept that file. Files must be 5 MiB or smaller; please use the AIOL dashboard for this upload.\n"
                                "این فایل پذیرفته نشد. حجم هر فایل باید حداکثر ۵ مگابایت باشد؛ برای بارگذاری از داشبورد AIOL استفاده کنید.",
                                now=event_at,
                            )
                            accepted += 1
                            continue
                        db.rollback()
                        raise HTTPException(503, "WhatsApp media download is temporarily unavailable; retry the webhook.") from None

                result: dict = {}
                try:
                    result = channels.ingest_text_message(
                        db, channel="whatsapp", external_chat_id=sender, external_user_id=sender,
                        external_message_id=provider_message_id, text=text or "",
                        display_name=contacts.get(sender), now=event_at, attachment=attachment,
                    )
                    db.commit()
                except IntegrityError:
                    channels.discard_inbound_attachment(result.get("attachment_cleanup"))
                    db.rollback()
                    result = {"state": "duplicate"}
                except channels.ChannelDeliveryError:
                    channels.discard_inbound_attachment(result.get("attachment_cleanup"))
                    db.rollback()
                    raise HTTPException(503, "Private support attachment storage is temporarily unavailable; retry the webhook.") from None
                except Exception:
                    channels.discard_inbound_attachment(result.get("attachment_cleanup"))
                    db.rollback()
                    raise
                if result["state"] == "unlinked":
                    _safe_notice("whatsapp", sender, _bilingual_link_hint(), now=event_at)
                elif result["state"] == "too_long":
                    _safe_notice("whatsapp", sender, "Please keep each message under 8,000 characters.\nلطفاً هر پیام را کوتاه‌تر از ۸۰۰۰ نویسه ارسال کنید.", now=event_at)
                elif result["state"] in ("attachment_too_large", "invalid_attachment"):
                    _safe_notice(
                        "whatsapp", sender,
                        "I couldn't accept that file. Files must be 5 MiB or smaller; please use the AIOL dashboard for this upload.\n"
                        "این فایل پذیرفته نشد. حجم هر فایل باید حداکثر ۵ مگابایت باشد؛ برای بارگذاری از داشبورد AIOL استفاده کنید.",
                        now=event_at,
                    )
                accepted += 1
    return {"accepted": accepted}


@router.get("/admin/support/channels/outbox")
def admin_outbox(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    actor: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    from sqlalchemy import select
    from app.models.support_channel import SupportChannelOutbox

    query = select(SupportChannelOutbox).order_by(
        SupportChannelOutbox.created_at.desc(), SupportChannelOutbox.id.desc()
    ).limit(limit)
    if status_filter:
        if status_filter not in ("pending", "sending", "sent", "failed", "blocked"):
            raise HTTPException(422, "Unsupported delivery status.")
        query = select(SupportChannelOutbox).where(
            SupportChannelOutbox.status == status_filter
        ).order_by(SupportChannelOutbox.created_at.desc(), SupportChannelOutbox.id.desc()).limit(limit)
    rows = db.scalars(query).all()
    return {"items": [{
        "id": str(row.id), "provider": row.provider, "status": row.status,
        "attempts": row.attempts, "last_error": row.last_error,
        "created_at": row.created_at.isoformat(),
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
    } for row in rows]}
