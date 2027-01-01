"""Localized lifecycle and support email enqueueing plus durable SMTP outbox processing."""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import re
from datetime import datetime, timedelta, timezone
from string import Template
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.enums import UserStatus
from app.models.lifecycle_email import EmailCampaign, EmailOutbox
from app.models.support_ticket import SupportTicket, SupportTicketMessage
from app.models.user import User
from app.services import email_delivery, coupon_service

_DEFAULTS: dict[str, dict[str, Any]] = {
    "welcome": {
        "enabled": True, "delay_minutes": 0, "inactivity_days": 0, "coupon_code": None,
        "subject_en": "Welcome to AI Operating Layer",
        "body_en": "Hello $name,\n\nWelcome to AI Operating Layer. Your account is ready. Open your dashboard to add sources, build knowledge, and manage your workspace:\n$dashboard_url\n\nComplete your profile with your role and country so we can tailor your workspace:\n$dashboard_url\n\nIf you need help, reply to this email or open a support ticket.",
        "subject_fa": "به هوش مصنوعی لایه عملیاتی خوش آمدید",
        "body_fa": "سلام $name،\n\nحساب شما در AI Operating Layer آماده است. برای افزودن منابع، ساخت دانش و مدیریت فضای کاری وارد داشبورد شوید:\n$dashboard_url\n\nبرای تکمیل پروفایل، عنوان شغلی و کشور خود را ثبت کنید:\n$dashboard_url\n\nبرای دریافت راهنمایی، به این ایمیل پاسخ دهید یا تیکت پشتیبانی ثبت کنید.",
    },
    "profile_completion": {
        "enabled": True, "delay_minutes": 1440, "inactivity_days": 0, "coupon_code": None,
        "subject_en": "Complete your AIOL profile",
        "body_en": "Hello $name,\n\nA few profile details help us tailor your workspace and support. Add your role and country in Profile settings:\n$dashboard_url\n\nYou can update this at any time.",
        "subject_fa": "تکمیل اطلاعات پروفایل AIOL",
        "body_fa": "سلام $name،\n\nتکمیل چند مورد از اطلاعات پروفایل به تنظیم فضای کاری و پشتیبانی بهتر کمک می‌کند. عنوان شغلی و کشور خود را در تنظیمات پروفایل وارد کنید:\n$dashboard_url\n\nهر زمان بخواهید می‌توانید این اطلاعات را تغییر دهید.",
    },
    "inactive_90d": {
        "enabled": True, "delay_minutes": 0, "inactivity_days": 90, "coupon_code": None,
        "subject_en": "Your AIOL workspace is waiting",
        "body_en": "Hello $name,\n\nIt has been a while since you visited. Come back to your workspace and use code $code for $discount off an eligible wallet top-up:\n$dashboard_url\n\nThis product update email was sent because you opted in. You can unsubscribe at any time.",
        "subject_fa": "فضای کاری AIOL منتظر بازگشت شماست",
        "body_fa": "سلام $name،\n\nمدتی از آخرین بازدید شما گذشته است. به فضای کاری خود برگردید و کد $code را برای $discount تخفیف روی شارژ واجدشرایط کیف پول استفاده کنید:\n$dashboard_url\n\nاین پیام به دلیل موافقت شما با دریافت خبرهای محصول ارسال شده است. هر زمان بخواهید می‌توانید لغو اشتراک کنید.",
    },
    "account_deletion_warning": {
        'enabled': False,
        'delay_minutes': 0,
        'inactivity_days': 0,
        'coupon_code': None,
        'subject_en': 'Important notice about your AIOL account',
        'body_en': 'Hello $name,\n\nAn administrator has asked us to contact you about the possible deletion of your account. No deletion has been performed by this notice. Sign in to review your account or contact support to discuss the next steps:\n$dashboard_url\n\nIf you believe this notice is incorrect, reply to this email or open a support ticket.',
        'subject_fa': '\u0647\u0634\u062f\u0627\u0631 \u062f\u0631\u0628\u0627\u0631\u0647\u0654 \u0627\u062d\u062a\u0645\u0627\u0644 \u062d\u0630\u0641 \u062d\u0633\u0627\u0628 AIOL',
        'body_fa': '\u0633\u0644\u0627\u0645 $name\u060c\n\n\u06cc\u06a9\u06cc \u0627\u0632 \u0645\u062f\u06cc\u0631\u0627\u0646 \u0627\u0632 \u0645\u0627 \u062e\u0648\u0627\u0633\u062a\u0647 \u0627\u0633\u062a \u062f\u0631\u0628\u0627\u0631\u0647\u0654 \u0627\u062d\u062a\u0645\u0627\u0644 \u062d\u0630\u0641 \u062d\u0633\u0627\u0628 \u0634\u0645\u0627 \u0628\u0627 \u0634\u0645\u0627 \u062a\u0645\u0627\u0633 \u0628\u06af\u06cc\u0631\u06cc\u0645. \u0628\u0627 \u0627\u0631\u0633\u0627\u0644 \u0627\u06cc\u0646 \u067e\u06cc\u0627\u0645 \u0647\u06cc\u0686 \u062d\u0630\u0641\u06cc \u0627\u0646\u062c\u0627\u0645 \u0646\u0634\u062f\u0647 \u0627\u0633\u062a. \u0628\u0631\u0627\u06cc \u0628\u0631\u0631\u0633\u06cc \u062d\u0633\u0627\u0628 \u06cc\u0627 \u06af\u0641\u062a\u200c\u0648\u06af\u0648 \u062f\u0631\u0628\u0627\u0631\u0647\u0654 \u0645\u0631\u0627\u062d\u0644 \u0628\u0639\u062f\u06cc \u0648\u0627\u0631\u062f \u062f\u0627\u0634\u0628\u0648\u0631\u062f \u0634\u0648\u06cc\u062f \u06cc\u0627 \u0628\u0627 \u067e\u0634\u062a\u06cc\u0628\u0627\u0646\u06cc \u062a\u0645\u0627\u0633 \u0628\u06af\u06cc\u0631\u06cc\u062f:\n$dashboard_url\n\n\u0627\u06af\u0631 \u0641\u06a9\u0631 \u0645\u06cc\u200c\u06a9\u0646\u06cc\u062f \u0627\u06cc\u0646 \u067e\u06cc\u0627\u0645 \u0627\u0634\u062a\u0628\u0627\u0647 \u0627\u0633\u062a\u060c \u0628\u0647 \u0647\u0645\u06cc\u0646 \u0627\u06cc\u0645\u06cc\u0644 \u067e\u0627\u0633\u062e \u062f\u0647\u06cc\u062f \u06cc\u0627 \u062a\u06cc\u06a9\u062a \u067e\u0634\u062a\u06cc\u0628\u0627\u0646\u06cc \u062b\u0628\u062a \u06a9\u0646\u06cc\u062f.',
    },
}
_CAMPAIGN_KEYS = set(_DEFAULTS)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _secret() -> bytes:
    value = settings.SECRET_KEY
    return (value.get_secret_value() if hasattr(value, "get_secret_value") else str(value)).encode("utf-8")


def _base_url() -> str | None:
    return (settings.PUBLIC_BASE_URL or "").strip().rstrip("/") or None


def _campaign_row(db: Session, key: str) -> EmailCampaign | None:
    return db.scalar(select(EmailCampaign).where(EmailCampaign.campaign_key == key))


def ensure_default_campaigns(db: Session) -> None:
    for key, default in _DEFAULTS.items():
        if _campaign_row(db, key) is None:
            db.add(EmailCampaign(campaign_key=key, **default))
    db.flush()


def campaign_data(row: EmailCampaign | None, key: str) -> dict:
    base = dict(_DEFAULTS[key])
    if row is not None:
        for name in base:
            base[name] = getattr(row, name)
    base["campaign_key"] = key
    return base


def list_campaigns(db: Session) -> list[dict]:
    ensure_default_campaigns(db)
    rows = {r.campaign_key: r for r in db.scalars(select(EmailCampaign)).all()}
    return [campaign_data(rows.get(key), key) for key in _DEFAULTS]


def save_campaign(db: Session, *, key: str, values: dict, actor: User) -> EmailCampaign:
    if key not in _CAMPAIGN_KEYS:
        raise HTTPException(404, "Email campaign not found.")
    ensure_default_campaigns(db)
    row = _campaign_row(db, key)
    if row is None:
        row = EmailCampaign(campaign_key=key, **_DEFAULTS[key])
        db.add(row)
        db.flush()
    for name, value in values.items():
        if name in _DEFAULTS[key]:
            setattr(row, name, value)
    row.updated_by_user_id = actor.id
    return row


def _unsubscribe_token(user_id: UUID) -> str:
    payload = base64.urlsafe_b64encode(str(user_id).encode("ascii")).decode("ascii").rstrip("=")
    signature = hmac.new(_secret(), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return payload + "." + signature


def verify_unsubscribe_token(token: str) -> UUID:
    try:
        payload, signature = token.split(".", 1)
        expected = hmac.new(_secret(), payload.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode("ascii")
        return UUID(raw)
    except (ValueError, UnicodeError):
        raise HTTPException(400, "Unsubscribe link is invalid.") from None


def _html_message(*, language: str, subject: str, body: str, dashboard_url: str | None,
                  unsubscribe_url: str | None = None) -> str:
    direction = "rtl" if language == "fa" else "ltr"
    safe_body = "<br>".join(html.escape(line) for line in body.splitlines())
    cta = ""
    if dashboard_url:
        label = "ورود به داشبورد" if language == "fa" else "Open your dashboard"
        cta = ('<p style="margin:28px 0 8px"><a href="' + html.escape(dashboard_url, quote=True)
               + '" style="display:inline-block;background:#166b63;color:#fff;text-decoration:none;'
               'padding:12px 20px;border-radius:8px;font-weight:600">' + label + "</a></p>")
    unsubscribe = ""
    if unsubscribe_url:
        label = "لغو دریافت ایمیل‌های محصول" if language == "fa" else "Unsubscribe from product emails"
        unsubscribe = ('<p style="font-size:13px;margin-top:24px"><a href="'
                       + html.escape(unsubscribe_url, quote=True) + '">' + label + "</a></p>")
    return (
        '<!doctype html><html lang="' + language + '" dir="' + direction + '"><meta charset="utf-8">'
        '<body style="margin:0;background:#f3f6f7;font-family:Arial,sans-serif;color:#142d32">'
        '<main style="max-width:620px;margin:32px auto;padding:32px;background:#fff;border-radius:14px;'
        'border:1px solid #e1e9e9;line-height:1.75"><p style="color:#166b63;font-weight:700">'
        'AI OPERATING LAYER</p><h1 style="font-size:22px;line-height:1.35">'
        + html.escape(subject) + '</h1><p style="white-space:normal">' + safe_body + "</p>" + cta + unsubscribe
        + '<hr style="border:0;border-top:1px solid #e7eeee;margin:28px 0">'
        '<p style="font-size:12px;color:#60777a">AI Operating Layer</p></main></body></html>'
    )


def _render_campaign(db: Session, user: User, key: str, language: str, *, manual: bool = False) -> EmailOutbox:
    if key not in _CAMPAIGN_KEYS or language not in {"en", "fa"}:
        raise HTTPException(422, "Unsupported email campaign or language.")
    ensure_default_campaigns(db)
    row = _campaign_row(db, key)
    config = campaign_data(row, key)
    if not config["enabled"]:
        raise HTTPException(409, "This email campaign is disabled.")
    if user.status != UserStatus.ACTIVE or user.deleted_at is not None:
        raise HTTPException(409, "Email cannot be queued for an inactive account.")
    kind = "marketing" if key == "inactive_90d" else "transactional"
    if kind == "marketing":
        if user.marketing_optin_at is None or (
            user.marketing_optout_at is not None and user.marketing_optout_at >= user.marketing_optin_at
        ):
            raise HTTPException(403, "The user has not consented to product update emails.")
        if not _base_url():
            raise HTTPException(503, "Marketing email is disabled until PUBLIC_BASE_URL is configured.")
        if not coupon_service.campaign_coupon_available(db, config.get("coupon_code")):
            raise HTTPException(409, "An active scheduled discount code must be configured for this campaign.")
    elif key == "profile_completion" and user.profile_completed_at is not None:
        raise HTTPException(409, "The user's profile is already marked complete.")
    if key == "inactive_90d" and not manual:
        inactivity = max(1, int(config["inactivity_days"] or 90))
        if user.last_login_at is None or user.last_login_at > _now() - timedelta(days=inactivity):
            raise HTTPException(409, "The user has not been inactive for the campaign period.")

    code = config.get("coupon_code") or ""
    discount = ""
    if code:
        coupon = coupon_service.current_coupon(db, code)
        discount = f"{coupon.discount_value}%" if coupon.discount_type == "percent" else f"{settings.WALLET_CURRENCY} {coupon.discount_value / 100:.2f}"
    base_url = _base_url()
    dashboard_url = (settings.DASHBOARD_URL or (base_url + "/dashboard" if base_url else "")).strip()
    context = {"name": user.name, "code": code, "discount": discount, "dashboard_url": dashboard_url}
    subject = Template(config[f"subject_{language}"]).safe_substitute(context).strip()
    body = Template(config[f"body_{language}"]).safe_substitute(context).strip()
    if not subject or not body:
        raise HTTPException(422, "The campaign needs a subject and message in both supported languages.")

    if manual and key == "account_deletion_warning":
        # A repeated request cannot warn the same account twice in one UTC day.
        idempotency = f"account_deletion_warning:{user.id}:{_now().date().isoformat()}"
    else:
        idempotency = ("manual:" + uuid4().hex) if manual else (
            f"{key}:{user.id}" if key != "inactive_90d" else
            f"inactive_90d:{user.id}:{(user.last_login_at or user.created_at).isoformat()}"
        )
    existing = db.scalar(select(EmailOutbox).where(EmailOutbox.idempotency_key == idempotency))
    if existing is not None:
        return existing

    headers: dict[str, str] = {}
    if kind == "marketing":
        token = _unsubscribe_token(user.id)
        unsubscribe = f"{base_url}/api/v1/email/one-click-unsubscribe?token={token}"
        manual_unsubscribe = f"{base_url}/api/v1/email/unsubscribe?token={token}&lang={language}"
        headers = {
            "List-Unsubscribe": f"<{unsubscribe}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
        body += "\n\nTo unsubscribe, open: " + manual_unsubscribe
    entry = EmailOutbox(
        organization_id=user.organization_id, user_id=user.id, recipient=user.email,
        kind=kind, campaign_key=key, language=language, subject=subject, text_body=body,
        html_body=_html_message(language=language, subject=subject, body=body,
                                dashboard_url=dashboard_url or None,
                                unsubscribe_url=manual_unsubscribe if kind == "marketing" else None),
        headers=headers, idempotency_key=idempotency, triggered_login_at=user.last_login_at,
        status="pending", scheduled_at=_now() + (timedelta(minutes=config["delay_minutes"]) if key == "welcome" and not manual else timedelta(0)),
    )
    db.add(entry)
    db.flush()
    return entry


def record_successful_login(db: Session, user: User) -> None:
    # Serialize concurrent first sign-ins before deciding whether to queue welcome mail.
    locked_state = db.execute(
        select(User.id, User.last_login_at).where(User.id == user.id).with_for_update()
    ).one_or_none()
    if locked_state is None:
        return
    first_login = locked_state[1] is None
    user.last_login_at = _now()
    if first_login:
        try:
            language = "en"
            from app.models.user_preferences import UserPreferences
            preference = db.scalar(select(UserPreferences).where(
                UserPreferences.organization_id == user.organization_id,
                UserPreferences.user_id == user.id,
            ))
            if preference and preference.language in {"en", "fa"}:
                language = preference.language
            _render_campaign(db, user, "welcome", language)
        except HTTPException:
            # Account sign-in must not fail because an optional welcome template is misconfigured.
            pass
    db.flush()


def enqueue_manual_campaign(db: Session, *, user: User, key: str, language: str) -> EmailOutbox:
    return _render_campaign(db, user, key, language, manual=True)


def enqueue_admin_message(
    db: Session, *, user: User, subject: str, body: str, language: str, request_id: UUID,
) -> tuple[EmailOutbox, bool]:
    """Queue one direct admin message, keyed by account and request identity."""
    if language not in {"en", "fa"}:
        raise HTTPException(422, "Unsupported email language.")
    subject, body = subject.strip(), body.strip()
    if not subject or not body or "\r" in subject or "\n" in subject:
        raise HTTPException(422, "A non-empty, single-line subject and message are required.")
    base_url = _base_url()
    dashboard_url = (settings.DASHBOARD_URL or (base_url + "/dashboard" if base_url else "")).strip()
    text_body = body + (f"\n\nDashboard: {dashboard_url}" if dashboard_url else "")
    idempotency = f"admin-message:{user.id}:{request_id}"
    existing = db.scalar(select(EmailOutbox).where(EmailOutbox.idempotency_key == idempotency))
    if existing is not None:
        if (existing.user_id != user.id or existing.subject != subject
                or existing.language != language or existing.text_body != text_body):
            raise HTTPException(409, "This request ID has already been used for a different email.")
        return existing, False
    entry = EmailOutbox(
        organization_id=user.organization_id, user_id=user.id, recipient=user.email,
        kind="transactional", campaign_key="admin_message", language=language,
        subject=subject, text_body=text_body,
        html_body=_html_message(language=language, subject=subject, body=body,
                                dashboard_url=dashboard_url or None),
        headers={}, idempotency_key=idempotency, status="pending", scheduled_at=_now(),
    )
    db.add(entry)
    db.flush()
    return entry, True


def enqueue_support_message(db: Session, *, ticket: SupportTicket, message: SupportTicketMessage) -> EmailOutbox | None:
    owner = db.get(User, ticket.user_id)
    if owner is None:
        return None
    message_body = (message.body or "").strip()
    if not message_body:
        if not message.attachments:
            return None
        message_body = (
            "📎 فایل پیوست‌شده در داشبورد خصوصی پشتیبانی AIOL در دسترس است."
            if ticket.language == "fa"
            else "📎 The attachment is available in the private AIOL support dashboard."
        )
    if message.author_kind == "user":
        if message.source == "email":
            return None  # The inbound message already reached the support mailbox.
        recipient = settings.SUPPORT_EMAIL
        if not recipient:
            return None
        body_en = f"A customer replied to support ticket {ticket.id} ({ticket.subject}).\n\n{message_body}"
        body_fa = f"کاربر به تیکت پشتیبانی {ticket.id} با موضوع «{ticket.subject}» پاسخ داد.\n\n{message_body}"
        body = body_fa if ticket.language == "fa" else body_en
    else:
        recipient = owner.email
        body_en = f"Support replied to your ticket {ticket.id} ({ticket.subject}).\n\n{message_body}"
        body_fa = f"تیم پشتیبانی به تیکت {ticket.id} با موضوع «{ticket.subject}» پاسخ داد.\n\n{message_body}"
        body = body_fa if ticket.language == "fa" else body_en
    domain = settings.SUPPORT_EMAIL.rsplit("@", 1)[-1] if settings.SUPPORT_EMAIL else None
    reply_to = f"support+{ticket.id}@{domain}" if domain else None
    headers = {"Reply-To": reply_to} if reply_to else {}
    key = f"support:{ticket.id}:{message.id}"
    existing = db.scalar(select(EmailOutbox).where(EmailOutbox.idempotency_key == key))
    if existing is not None:
        return existing
    language = ticket.language if ticket.language in {"en", "fa"} else "en"
    subject = (f"پاسخ تیکت پشتیبانی: {ticket.subject}" if language == "fa"
               else f"AIOL support: {ticket.subject}")
    base_url = _base_url()
    entry = EmailOutbox(
        organization_id=ticket.organization_id, user_id=owner.id, recipient=str(recipient),
        kind="support", campaign_key="support_ticket", language=language,
        subject=subject, text_body=body,
        html_body=_html_message(language=language, subject=subject, body=body, dashboard_url=base_url + "/dashboard" if base_url else None),
        headers=headers, idempotency_key=key, status="pending", scheduled_at=_now(),
    )
    db.add(entry)
    db.flush()
    return entry


def scrub_support_ticket_notifications(db: Session, ticket: SupportTicket, *, message_id: UUID | None = None) -> int:
    """Remove message content and recipient PII from the app-side email outbox on ticket deletion.

    Sent-state metadata remains for audit. Pending, sending, and failed notifications are
    suppressed so queued support content is not delivered after the thread is deleted.
    """
    message_ids = [message_id] if message_id is not None else db.scalars(select(SupportTicketMessage.id).where(
        SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.organization_id == ticket.organization_id,
    )).all()
    if not message_ids:
        return 0
    keys = [f"support:{ticket.id}:{message_id}" for message_id in message_ids]
    result = db.execute(update(EmailOutbox).where(
        EmailOutbox.organization_id == ticket.organization_id,
        EmailOutbox.kind == "support",
        EmailOutbox.idempotency_key.in_(keys),
    ).values(
        organization_id=None,
        user_id=None,
        recipient="deleted@redacted.invalid",
        subject="[Deleted support conversation]",
        text_body="[Notification content removed after conversation deletion.]",
        html_body=None,
        headers={},
        status=case(
            (EmailOutbox.status.in_(("pending", "sending", "failed")), "suppressed"),
            else_=EmailOutbox.status,
        ),
        next_attempt_at=None,
        locked_until=None,
        last_error="Support conversation deleted; notification content purged.",
        updated_at=_now(),
    ))
    return int(result.rowcount or 0)


def schedule_due_lifecycle_emails(db: Session, *, limit: int = 250) -> dict[str, int]:
    ensure_default_campaigns(db)
    now = _now()
    configs = {x["campaign_key"]: x for x in list_campaigns(db)}
    queued = {"welcome": 0, "profile_completion": 0, "inactive_90d": 0}
    profile = configs["profile_completion"]
    if profile["enabled"]:
        cutoff = now - timedelta(minutes=profile["delay_minutes"])
        users = db.scalars(select(User).where(
            User.status == UserStatus.ACTIVE, User.deleted_at.is_(None), User.last_login_at.is_not(None),
            User.last_login_at <= cutoff, User.profile_completed_at.is_(None),
            ~select(EmailOutbox.id).where(
                EmailOutbox.user_id == User.id,
                EmailOutbox.campaign_key == "profile_completion",
            ).exists(),
        ).order_by(User.last_login_at).limit(limit).with_for_update(skip_locked=True)).all()
        for user in users:
            key = f"profile_completion:{user.id}"
            if db.scalar(select(EmailOutbox.id).where(EmailOutbox.idempotency_key == key)):
                continue
            language = "en"
            from app.models.user_preferences import UserPreferences
            pref = db.scalar(select(UserPreferences.language).where(
                UserPreferences.organization_id == user.organization_id,
                UserPreferences.user_id == user.id,
            ))
            if pref in {"en", "fa"}:
                language = pref
            _render_campaign(db, user, "profile_completion", language)
            queued["profile_completion"] += 1

    inactive = configs["inactive_90d"]
    if inactive["enabled"] and inactive["coupon_code"] and _base_url():
        coupon_active = coupon_service.campaign_coupon_available(db, inactive["coupon_code"])
        if coupon_active:
            days = max(1, inactive["inactivity_days"] or 90)
            cutoff = now - timedelta(days=days)
            users = db.scalars(select(User).where(
                User.status == UserStatus.ACTIVE, User.deleted_at.is_(None), User.last_login_at.is_not(None),
                User.last_login_at <= cutoff, User.marketing_optin_at.is_not(None),
                or_(User.marketing_optout_at.is_(None), User.marketing_optout_at < User.marketing_optin_at),
                ~select(EmailOutbox.id).where(
                    EmailOutbox.user_id == User.id,
                    EmailOutbox.campaign_key == "inactive_90d",
                    EmailOutbox.triggered_login_at == User.last_login_at,
                ).exists(),
            ).order_by(User.last_login_at).limit(limit).with_for_update(skip_locked=True)).all()
            for user in users:
                key = f"inactive_90d:{user.id}:{user.last_login_at.isoformat()}"
                if db.scalar(select(EmailOutbox.id).where(EmailOutbox.idempotency_key == key)):
                    continue
                language = "en"
                from app.models.user_preferences import UserPreferences
                pref = db.scalar(select(UserPreferences.language).where(
                    UserPreferences.organization_id == user.organization_id,
                    UserPreferences.user_id == user.id,
                ))
                if pref in {"en", "fa"}:
                    language = pref
                _render_campaign(db, user, "inactive_90d", language)
                queued["inactive_90d"] += 1
    db.commit()
    return queued


def process_email_outbox(db: Session, *, limit: int = 100) -> dict[str, int]:
    # Keep durable mail pending until delivery is configured; do not burn retries at deploy time.
    if not email_delivery.is_configured():
        return {"attempted": 0, "sent": 0, "failed": 0, "suppressed": 0}
    now = _now()
    attempted = sent = failed = suppressed = 0
    for _ in range(max(1, min(int(limit), 500))):
        row = db.scalar(select(EmailOutbox).where(
            or_(
                (EmailOutbox.status == "pending") & (EmailOutbox.scheduled_at <= now)
                & (or_(EmailOutbox.next_attempt_at.is_(None), EmailOutbox.next_attempt_at <= now)),
                (EmailOutbox.status == "sending") & (EmailOutbox.locked_until <= now),
            )
        ).order_by(EmailOutbox.scheduled_at, EmailOutbox.id).limit(1).with_for_update(skip_locked=True))
        if row is None:
            db.rollback()
            break
        user = db.get(User, row.user_id) if row.user_id else None
        if row.kind == "marketing":
            consent_ok = bool(user and user.marketing_optin_at and
                              (user.marketing_optout_at is None or user.marketing_optout_at < user.marketing_optin_at))
            login_ok = bool(user and row.triggered_login_at == user.last_login_at)
            if not consent_ok or not login_ok or not _base_url():
                row.status = "suppressed"
                row.last_error = "Marketing consent, login eligibility, or public unsubscribe URL is no longer valid."
                db.commit()
                suppressed += 1
                continue
        if user is not None and (user.status != UserStatus.ACTIVE or user.deleted_at is not None):
            row.status = "suppressed"
            row.last_error = "Account is not active."
            db.commit()
            suppressed += 1
            continue
        if user is not None:
            account_recipient = user.email.casefold()
            support_recipient = (settings.SUPPORT_EMAIL or "").casefold()
            recipient = row.recipient.casefold()
            recipient_is_valid = (recipient == account_recipient or
                                  (row.kind == "support" and support_recipient and recipient == support_recipient))
            if not recipient_is_valid:
                row.status = "suppressed"
                row.last_error = "The recipient no longer matches an allowed account or support address."
                db.commit()
                suppressed += 1
                continue
        row.status = "sending"
        row.locked_until = now + timedelta(minutes=5)
        row.attempts = (row.attempts or 0) + 1
        row.last_attempt_at = now
        row.last_error = None
        outbox_id, outbox_kind, outbox_key = row.id, row.kind, row.idempotency_key
        snapshot = {
            "to": row.recipient, "subject": row.subject, "body": row.text_body,
            "html_body": row.html_body, "headers": dict(row.headers or {}),
        }
        db.commit()
        if outbox_kind == "support":
            parts = (outbox_key or "").split(":", 2)
            try:
                ticket_id = UUID(parts[1]) if len(parts) == 3 and parts[0] == "support" else None
            except ValueError:
                ticket_id = None
            db.expire_all()
            current = db.get(EmailOutbox, outbox_id)
            ticket_exists = ticket_id is not None and db.get(SupportTicket, ticket_id) is not None
            if current is None or current.status != "sending" or not ticket_exists:
                if current is not None and current.status == "sending":
                    current.organization_id = None
                    current.user_id = None
                    current.recipient = "deleted@redacted.invalid"
                    current.subject = "[Deleted support conversation]"
                    current.text_body = "[Notification content removed after conversation deletion.]"
                    current.html_body = None
                    current.headers = {}
                    current.status = "suppressed"
                    current.next_attempt_at = None
                    current.locked_until = None
                    current.last_error = "Support conversation no longer exists."
                    current.updated_at = _now()
                db.commit()
                suppressed += 1
                continue
        attempted += 1
        try:
            email_delivery.send(**snapshot)
        except email_delivery.DeliveryNotConfigured as exc:
            error = str(exc)[:500]
        except email_delivery.DeliveryFailed as exc:
            error = str(exc)[:500] or "Email delivery failed."
        except Exception as exc:  # noqa: BLE001
            error = type(exc).__name__[:500]
        else:
            current = db.get(EmailOutbox, outbox_id)
            if current is not None:
                current.status, current.sent_at, current.locked_until, current.last_error = "sent", _now(), None, None
                db.commit()
            sent += 1
            continue

        current = db.get(EmailOutbox, outbox_id)
        if current is not None:
            current.last_error = error
            current.locked_until = None
            if current.attempts >= 10:
                current.status = "failed"
            else:
                current.status = "pending"
                current.next_attempt_at = _now() + timedelta(hours=min(48, 2 ** min(current.attempts, 5)))
            db.commit()
        failed += 1
    return {"attempted": attempted, "sent": sent, "failed": failed, "suppressed": suppressed}
