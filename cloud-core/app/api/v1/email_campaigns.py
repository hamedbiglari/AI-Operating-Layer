"""Bilingual lifecycle email administration, user consent, and RFC 8058 one-click unsubscribe."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from html import escape
from typing import Literal
from uuid import UUID
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.enums import UserStatus
from app.models.lifecycle_email import EmailOutbox
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.security.dependencies import get_current_user, require_platform_admin
from app.services import email_campaign_service
from app.services.audit import record_audit_log
from app.services import email_delivery

router = APIRouter(tags=["email"])
logger = logging.getLogger(__name__)


class CampaignUpdate(BaseModel):
    enabled: bool | None = None
    delay_minutes: int | None = Field(default=None, ge=0, le=525600)
    inactivity_days: int | None = Field(default=None, ge=0, le=3650)
    coupon_code: str | None = Field(default=None, max_length=40)
    subject_en: str | None = Field(default=None, min_length=1, max_length=300)
    body_en: str | None = Field(default=None, min_length=1, max_length=5000)
    subject_fa: str | None = Field(default=None, min_length=1, max_length=300)
    body_fa: str | None = Field(default=None, min_length=1, max_length=5000)

    @model_validator(mode="after")
    def validate_subjects(self):
        if not self.model_fields_set:
            raise ValueError("At least one field is required.")
        for name in self.model_fields_set:
            if name != "coupon_code" and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null; omit the field to leave it unchanged.")
        for name in ("subject_en", "body_en", "subject_fa", "body_fa"):
            value = getattr(self, name)
            if value is not None:
                value = value.strip()
                if not value:
                    raise ValueError(f"{name} must contain non-whitespace text.")
                setattr(self, name, value)
        for value in (self.subject_en, self.subject_fa):
            if value and ("\r" in value or "\n" in value):
                raise ValueError("Email subject lines must be a single line.")
        return self

    model_config = {"extra": "forbid"}


class SendCampaign(BaseModel):
    language: Literal["auto", "en", "fa"] = "auto"

    model_config = {"extra": "forbid"}


class SendUserMessage(BaseModel):
    request_id: UUID
    language: Literal["auto", "en", "fa"] = "auto"
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=5000)

    @model_validator(mode="after")
    def validate_message(self):
        self.subject = self.subject.strip()
        self.body = self.body.strip()
        if not self.subject or not self.body or "\r" in self.subject or "\n" in self.subject:
            raise ValueError("A non-empty, single-line subject and message are required.")
        return self

    model_config = {"extra": "forbid"}


class MarketingPreference(BaseModel):
    receive_product_updates: bool

    model_config = {"extra": "forbid"}


def _outbox(row: EmailOutbox) -> dict:
    return {"id": row.id, "recipient": row.recipient, "user_id": row.user_id,
            "kind": row.kind, "campaign_key": row.campaign_key, "language": row.language,
            "subject": row.subject, "status": row.status, "scheduled_at": row.scheduled_at,
            "attempts": row.attempts, "sent_at": row.sent_at, "last_error": row.last_error}


@router.get("/users/me/marketing-preferences")
def get_marketing_preferences(user: User = Depends(get_current_user)) -> dict:
    enabled = bool(user.marketing_optin_at and
                   (user.marketing_optout_at is None or user.marketing_optout_at < user.marketing_optin_at))
    return {"receive_product_updates": enabled, "opted_in_at": user.marketing_optin_at,
            "opted_out_at": user.marketing_optout_at}


@router.put("/users/me/marketing-preferences")
def set_marketing_preferences(payload: MarketingPreference, user: User = Depends(get_current_user),
                              db: Session = Depends(get_db)) -> dict:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    if payload.receive_product_updates:
        user.marketing_optin_at = now
        user.marketing_optout_at = None
        action = "email.marketing_opted_in"
    else:
        user.marketing_optout_at = now
        action = "email.marketing_opted_out"
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
        action=action, resource_type="email_preferences", resource_id=user.id)
    db.commit()
    return get_marketing_preferences(user)


@router.get("/admin/email/campaigns")
def list_campaigns(actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    items = email_campaign_service.list_campaigns(db)
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="email.campaigns_read", resource_type="email_campaigns")
    db.commit()
    return {"items": items, "public_base_url_configured": bool(settings.PUBLIC_BASE_URL),
            "smtp_configured": email_delivery.is_configured(),
            "smtp_missing_configuration": email_delivery.missing_configuration()}


@router.put("/admin/email/campaigns/{campaign_key}")
def update_campaign(campaign_key: str, payload: CampaignUpdate,
                    actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    values = payload.model_dump(exclude_unset=True)
    if "coupon_code" in values:
        values["coupon_code"] = (values["coupon_code"] or "").strip().upper() or None
    if campaign_key == "inactive_90d" and values.get("inactivity_days", 90) not in range(30, 366):
        raise HTTPException(422, "Reactivation campaigns must wait between 30 and 365 days.")
    row = email_campaign_service.save_campaign(db, key=campaign_key, values=values, actor=actor)
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="email.campaign_updated", resource_type="email_campaign",
        resource_id=row.id, new_value={"campaign_key": campaign_key, **values})
    db.commit()
    db.refresh(row)
    return email_campaign_service.campaign_data(row, campaign_key)


@router.post("/admin/email/campaigns/{campaign_key}/users/{user_id}/send", status_code=202)
def send_campaign_to_user(campaign_key: str, user_id: UUID, payload: SendCampaign,
                          actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None or target.deleted_at is not None:
        raise HTTPException(404, "User not found.")
    language = payload.language
    if language == "auto":
        pref = db.scalar(select(UserPreferences.language).where(
            UserPreferences.organization_id == target.organization_id,
            UserPreferences.user_id == target.id,
        ))
        language = pref if pref in {"en", "fa"} else "en"
    entry = email_campaign_service.enqueue_manual_campaign(db, user=target, key=campaign_key, language=language)
    record_audit_log(db, organization_id=target.organization_id, user_id=actor.id,
        action="email.campaign_sent_manually", resource_type="email_campaign",
        resource_id=entry.id, new_value={"campaign_key": campaign_key, "language": language,
                                         "target_user_id": str(target.id)})
    db.commit()
    db.refresh(entry)
    _kick_email_outbox()
    return _outbox(entry)


@router.post("/admin/email/users/{user_id}/send", status_code=202)
def send_admin_message_to_user(
    user_id: UUID,
    payload: SendUserMessage,
    actor: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None or target.deleted_at is not None:
        raise HTTPException(404, "User not found.")
    if target.status != UserStatus.ACTIVE:
        raise HTTPException(409, "Email can only be queued for an active account.")

    language = payload.language
    if language == "auto":
        pref = db.scalar(select(UserPreferences.language).where(
            UserPreferences.organization_id == target.organization_id,
            UserPreferences.user_id == target.id,
        ))
        language = pref if pref in {"en", "fa"} else "en"

    entry, created = email_campaign_service.enqueue_admin_message(
        db,
        user=target,
        subject=payload.subject,
        body=payload.body,
        language=language,
        request_id=payload.request_id,
    )
    if created:
        record_audit_log(
            db,
            organization_id=target.organization_id,
            user_id=actor.id,
            action="email.admin_message_queued",
            resource_type="email_outbox",
            resource_id=entry.id,
            new_value={"target_user_id": str(target.id), "language": language},
        )
    db.commit()
    db.refresh(entry)
    _kick_email_outbox()
    return _outbox(entry)


def _kick_email_outbox() -> None:
    try:
        from app.workers.tasks import dispatch_email_outbox
        dispatch_email_outbox.delay()
    except Exception as exc:  # noqa: BLE001
        # The durable outbox is picked up by the periodic worker; expose broker
        # trouble to operators without logging any email content or credentials.
        logger.warning("Could not enqueue email outbox dispatch; periodic worker will retry (%s).",
                       type(exc).__name__)


@router.post("/admin/email/outbox/{outbox_id}/retry", status_code=202)
def retry_email_outbox(outbox_id: UUID, actor: User = Depends(require_platform_admin),
                       db: Session = Depends(get_db)):
    row = db.scalar(select(EmailOutbox).where(EmailOutbox.id == outbox_id).with_for_update())
    if row is None:
        raise HTTPException(404, "Email delivery record not found.")
    if row.status != "failed":
        raise HTTPException(409, "Only failed email deliveries can be retried.")
    if not email_delivery.is_configured():
        raise HTTPException(503, "Configure SMTP before retrying email.")
    previous_attempts = row.attempts
    row.status, row.attempts = "pending", 0
    row.next_attempt_at, row.locked_until, row.last_error = datetime.now(timezone.utc), None, None
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="email.outbox_retried", resource_type="email_outbox", resource_id=row.id,
        old_value={"status": "failed", "attempts": previous_attempts})
    db.commit()
    db.refresh(row)
    _kick_email_outbox()
    return _outbox(row)


@router.get("/admin/email/outbox")
def list_email_outbox(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                      status_filter: str | None = Query(None, alias="status"),
                      campaign_key: str | None = None,
                      actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    stmt = select(EmailOutbox)
    if status_filter:
        if status_filter not in {"pending", "sending", "sent", "failed", "suppressed"}:
            raise HTTPException(422, "Unsupported outbox status.")
        stmt = stmt.where(EmailOutbox.status == status_filter)
    if campaign_key:
        stmt = stmt.where(EmailOutbox.campaign_key == campaign_key)
    total = db.scalar(select(__import__("sqlalchemy").func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(EmailOutbox.created_at.desc(), EmailOutbox.id.desc())
                      .limit(limit).offset(offset)).all()
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
        action="email.outbox_read", resource_type="email_outbox",
        new_value={"status": status_filter, "campaign_key": campaign_key})
    db.commit()
    return {"items": [_outbox(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/email/unsubscribe", response_class=HTMLResponse)
def unsubscribe_page(token: str = Query(min_length=10, max_length=300),
                     lang: Literal["en", "fa"] = "en"):
    email_campaign_service.verify_unsubscribe_token(token)
    action = "/api/v1/email/one-click-unsubscribe?token=" + escape(token, quote=True)
    if lang == "fa":
        page = (
            '<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><title>تنظیمات ایمیل</title>'
            '<body style="font:16px Arial;max-width:620px;margin:60px auto;padding:24px;color:#142d32">'
            '<h1>تنظیمات ایمیل</h1><p>برای لغو دریافت ایمیل‌های به‌روزرسانی محصول AIOL تأیید کنید.</p>'
            '<form method="post" action="' + action + '">'
            '<button style="padding:12px 18px" type="submit" name="List-Unsubscribe" value="One-Click">'
            'لغو اشتراک</button></form></body></html>'
        )
    else:
        page = (
            '<!doctype html><html lang="en" dir="ltr"><meta charset="utf-8"><title>Email preferences</title>'
            '<body style="font:16px Arial;max-width:620px;margin:60px auto;padding:24px;color:#142d32">'
            '<h1>Email preferences</h1><p>Confirm that you want to stop AIOL product update emails.</p>'
            '<form method="post" action="' + action + '">'
            '<button style="padding:12px 18px" type="submit" name="List-Unsubscribe" value="One-Click">'
            'Unsubscribe</button></form></body></html>'
        )
    return HTMLResponse(page)


@router.post("/email/one-click-unsubscribe", status_code=204)
async def one_click_unsubscribe(request: Request, token: str = Query(min_length=10, max_length=300),
                                db: Session = Depends(get_db)) -> Response:
    from datetime import datetime, timezone

    body = (await request.body())[:2048].decode("utf-8", "replace")
    form = parse_qs(body, keep_blank_values=True)
    if form.get("List-Unsubscribe") != ["One-Click"]:
        raise HTTPException(400, "Invalid one-click unsubscribe request.")
    user_id = email_campaign_service.verify_unsubscribe_token(token)
    user = db.get(User, user_id)
    if user is not None:
        user.marketing_optout_at = datetime.now(timezone.utc)
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
            action="email.marketing_opted_out", resource_type="email_preferences", resource_id=user.id)
        db.commit()
    return Response(status_code=204)
