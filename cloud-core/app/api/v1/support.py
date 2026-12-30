"""Customer support inbox: persistent user/admin conversations with ticket workflow."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from tempfile import SpooledTemporaryFile
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import text, String, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.db.session import get_db
from app.models.support_ticket import SupportTicket, SupportTicketAttachment, SupportTicketMessage
from app.models.user import User
from app.schemas.common import Page, PaginationParams, SortParams, apply_sort
from app.security.dependencies import get_current_user, require_platform_admin
from app.services.audit import record_audit_log
from app.services import email_campaign_service

router = APIRouter(tags=["support"])
logger = logging.getLogger(__name__)
_STATUSES = {"open", "waiting_on_user", "waiting_on_admin", "closed"}


def _kick_email_outbox() -> None:
    try:
        from app.workers.tasks import dispatch_email_outbox
        dispatch_email_outbox.delay()
    except Exception as exc:  # noqa: BLE001
        # The durable outbox is picked up by the periodic worker. Keep broker
        # failure visible without logging private message content.
        logger.warning("Could not enqueue support email dispatch; periodic worker will retry (%s).",
                       type(exc).__name__)


def _kick_support_dialogue(db: Session, payload: dict) -> None:
    try:
        from app.workers.tasks import run_support_vacation_dialogue
        run_support_vacation_dialogue.delay(**payload)
        return
    except Exception:  # noqa: BLE001
        logger.exception("Could not enqueue vacation support dialogue for ticket %s", payload.get("ticket_id"))

    # Keep the customer informed if the broker is unavailable. The durable
    # incoming support message has already been committed and emailed to staff.
    try:
        from app.services.support_dialogue import finish_queued_reply

        finish_queued_reply(db, **payload, answer=None)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("Could not finalize vacation support handoff for ticket %s", payload.get("ticket_id"))


def _kick_channel_outbox() -> None:
    try:
        from app.workers.tasks import dispatch_support_channel_outbox
        dispatch_support_channel_outbox.delay()
    except Exception:  # noqa: BLE001
        # The durable channel outbox is picked up by the periodic worker.
        pass


class TicketCreate(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    category: str = Field(default="other", pattern="^(account|billing|knowledge|technical|other)$")
    priority: str = Field(default="normal", pattern="^(low|normal|high|urgent)$")
    language: str = Field(default="en", pattern="^(en|fa)$")
    message: str = Field(min_length=1, max_length=8000)

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str) -> str:
        value = value.strip()
        if not value or "\r" in value or "\n" in value:
            raise ValueError("Ticket subjects must be a non-empty single line.")
        return value

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Ticket messages must contain non-whitespace text.")
        return value

    model_config = {"extra": "forbid"}


class MessageCreate(BaseModel):
    body: str = Field(default="", max_length=8000)
    attachment_ids: list[UUID] = Field(default_factory=list, max_length=5)

    @field_validator("body")
    @classmethod
    def normalize_body(cls, value: str) -> str:
        return value.strip()

    @field_validator("attachment_ids")
    @classmethod
    def unique_attachments(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("An attachment may only be included once.")
        return value

    model_config = {"extra": "forbid"}


class TicketPatch(BaseModel):
    status: str = Field(pattern="^(open|waiting_on_user|waiting_on_admin|closed)$")
    priority: str | None = Field(default=None, pattern="^(low|normal|high|urgent)$")
    model_config = {"extra": "forbid"}


class InboundEmail(BaseModel):
    to: EmailStr
    from_email: EmailStr
    text: str = Field(min_length=1, max_length=8000)
    message_id: str = Field(min_length=1, max_length=255)
    model_config = {"extra": "forbid"}


def _out(ticket: SupportTicket, admin: bool = False) -> dict:
    item = {"id": str(ticket.id), "subject": ticket.subject, "category": ticket.category,
            "priority": ticket.priority, "status": ticket.status, "language": ticket.language,
            "last_message_at": ticket.last_message_at.isoformat(),
            "closed_at": ticket.closed_at.isoformat() if ticket.closed_at else None,
            "channel_provider": ticket.channel_provider,
            "created_at": ticket.created_at.isoformat()}
    if admin:
        item.update(user_id=str(ticket.user_id), organization_id=str(ticket.organization_id))
    return item


def _msg(row: SupportTicketMessage, admin: bool = False) -> dict:
    prefix = "/admin/support/tickets" if admin else "/support/tickets"
    attachments = []
    for item in row.attachments:
        attachments.append({
            "id": str(item.id),
            "filename": item.filename,
            "content_type": item.content_type,
            "byte_size": item.byte_size,
            "created_at": item.created_at.isoformat(),
            "download_url": f"{prefix}/{row.ticket_id}/attachments/{item.id}",
        })
    return {"id": str(row.id), "ticket_id": str(row.ticket_id), "author_kind": row.author_kind,
            "source": row.source, "provider": row.provider, "body": row.body,
            "attachments": attachments, "created_at": row.created_at.isoformat()}


def _owned(db: Session, user: User, ticket_id: UUID, lock: bool = False) -> SupportTicket:
    q = select(SupportTicket).where(SupportTicket.id == ticket_id,
        SupportTicket.organization_id == user.organization_id, SupportTicket.user_id == user.id)
    row = db.scalar(q.with_for_update() if lock else q)
    if row is None:
        raise HTTPException(404, "Support conversation not found.")
    return row


def _admin(db: Session, ticket_id: UUID, lock: bool = False) -> SupportTicket:
    q = select(SupportTicket).where(SupportTicket.id == ticket_id)
    row = db.scalar(q.with_for_update() if lock else q)
    if row is None:
        raise HTTPException(404, "Support conversation not found.")
    return row


def _append(db: Session, ticket: SupportTicket, actor: User, kind: str, body: str,
            source: str = "dashboard", provider: str | None = None, external_id: str | None = None,
            attachment_ids: list[UUID] | None = None):
    body = body.strip()
    attachment_ids = attachment_ids or []
    if not body and not attachment_ids:
        raise HTTPException(422, "Message text or at least one attachment is required.")
    pending_attachments: list[SupportTicketAttachment] = []
    if attachment_ids:
        if len(attachment_ids) > 5 or len(set(attachment_ids)) != len(attachment_ids):
            raise HTTPException(422, "A message may include up to five unique attachments.")
        pending_attachments = db.scalars(
            select(SupportTicketAttachment)
            .where(
                SupportTicketAttachment.id.in_(attachment_ids),
                SupportTicketAttachment.organization_id == ticket.organization_id,
                SupportTicketAttachment.ticket_id == ticket.id,
                SupportTicketAttachment.uploaded_by_user_id == actor.id,
                SupportTicketAttachment.message_id.is_(None),
                SupportTicketAttachment.expires_at > datetime.now(timezone.utc),
            )
            .with_for_update()
        ).all()
        if len(pending_attachments) != len(attachment_ids):
            raise HTTPException(422, "One or more attachments are expired or unavailable.")
    if attachment_ids:
        notice = (
            "📎 فایل پیوست‌شده در داشبورد خصوصی پشتیبانی AIOL در دسترس است."
            if ticket.language == "fa"
            else "📎 The attachment is available in the private AIOL support dashboard."
        )
        body = f"{body}\n\n{notice}".strip()
    if external_id and db.scalar(select(SupportTicketMessage.id).where(
            SupportTicketMessage.provider == provider,
            SupportTicketMessage.external_message_id == external_id)):
        raise HTTPException(409, "This provider message was already imported.")
    row = SupportTicketMessage(organization_id=ticket.organization_id, ticket_id=ticket.id,
        author_user_id=actor.id, author_kind=kind, source=source, body=body,
        provider=provider, external_message_id=external_id)
    ticket.last_message_at = datetime.now(timezone.utc)
    ticket.closed_at = None
    ticket.status = "waiting_on_admin" if kind == "user" else "waiting_on_user"
    db.add(row)
    db.flush()
    for attachment in pending_attachments:
        attachment.message_id = row.id
        attachment.expires_at = None
    if pending_attachments:
        row.attachments = pending_attachments
    return row


_MAX_SUPPORT_ATTACHMENT_BYTES = 5 * 1024 * 1024
_MAX_SUPPORT_PENDING_ATTACHMENTS = 10
_SUPPORT_ATTACHMENT_TTL = timedelta(minutes=15)


def _safe_attachment_content_type(value: str | None) -> str:
    candidate = (value or "").split(";", 1)[0].strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}", candidate):
        return "application/octet-stream"
    return candidate


def _clean_attachment_name(value: str | None) -> str:
    name = (value or "attachment").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable() and unicodedata.category(ch) != "Cf").strip()
    name = name[:255].rstrip(". ")
    return name or "attachment"


def _attachment_response(item: SupportTicketAttachment, ticket: SupportTicket) -> Response:
    from app.services.support_attachment_storage import get_support_attachment_store

    try:
        payload = get_support_attachment_store().get(
            organization_id=ticket.organization_id,
            owner_user_id=ticket.user_id,
            attachment_id=item.id,
        )
    except (FileNotFoundError, PermissionError, OSError, ValueError):
        raise HTTPException(410, "Support attachment file is unavailable.")
    if len(payload) != item.byte_size or hashlib.sha256(payload).hexdigest() != item.sha256:
        raise HTTPException(410, "Support attachment file failed integrity verification.")
    fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", item.filename).strip("._")[:100] or "attachment"
    disposition = f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(item.filename, safe='')}"
    return Response(
        content=payload,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": disposition,
            "Content-Length": str(item.byte_size),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "ETag": f"\"{item.sha256}\"",
        },
    )


def _store_support_attachment(
    db: Session, ticket: SupportTicket, actor: User, upload: UploadFile
) -> dict:
    now = datetime.now(timezone.utc)
    pending_count = db.scalar(
        select(func.count()).select_from(SupportTicketAttachment).where(
            SupportTicketAttachment.organization_id == ticket.organization_id,
            SupportTicketAttachment.ticket_id == ticket.id,
            SupportTicketAttachment.uploaded_by_user_id == actor.id,
            SupportTicketAttachment.message_id.is_(None),
            SupportTicketAttachment.expires_at > now,
        )
    ) or 0
    if pending_count >= _MAX_SUPPORT_PENDING_ATTACHMENTS:
        raise HTTPException(429, "Too many pending uploads. Attach or remove existing files first.")
    data = upload.file.read(_MAX_SUPPORT_ATTACHMENT_BYTES + 1)
    if not data:
        raise HTTPException(422, "The attachment is empty.")
    if len(data) > _MAX_SUPPORT_ATTACHMENT_BYTES:
        raise HTTPException(413, "Each support attachment must be 5 MiB or smaller.")
    from app.services.support_attachment_storage import get_support_attachment_store

    attachment_id = uuid4()
    filename = _clean_attachment_name(upload.filename)
    store = get_support_attachment_store()
    from app.services.transaction_journal import get_transaction_journal

    try:
        store.restore_transactionally(
            organization_id=ticket.organization_id,
            owner_user_id=ticket.user_id,
            attachment_id=attachment_id,
            data=data,
            journal=get_transaction_journal(db),
        )
    except OSError:
        raise HTTPException(503, "Private support attachment storage is unavailable.")
    expires_at = now + _SUPPORT_ATTACHMENT_TTL
    item = SupportTicketAttachment(
        id=attachment_id,
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        uploaded_by_user_id=actor.id,
        filename=filename,
        content_type=_safe_attachment_content_type(upload.content_type),
        byte_size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        expires_at=expires_at,
    )
    result = {
        "id": str(attachment_id), "ticket_id": str(ticket.id), "filename": filename,
        "byte_size": len(data), "expires_at": expires_at.isoformat(),
    }
    try:
        db.add(item)
        record_audit_log(
            db, organization_id=ticket.organization_id, user_id=actor.id,
            action="support_ticket.attachment_uploaded", resource_type="support_ticket",
            resource_id=ticket.id,
            new_value={"filename": filename, "byte_size": len(data)},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return result


def _remove_attachment_files(organization_id: UUID, owner_user_id: UUID, attachment_ids: list[UUID]) -> None:
    from app.services.support_attachment_storage import get_support_attachment_store

    store = get_support_attachment_store()
    for attachment_id in attachment_ids:
        try:
            store.delete(
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                attachment_id=attachment_id,
            )
        except OSError:
            logger.exception("Could not remove a private support attachment file.")


def _find_attached_file(
    db: Session, ticket: SupportTicket, attachment_id: UUID
) -> SupportTicketAttachment:
    item = db.scalar(select(SupportTicketAttachment).where(
        SupportTicketAttachment.id == attachment_id,
        SupportTicketAttachment.organization_id == ticket.organization_id,
        SupportTicketAttachment.ticket_id == ticket.id,
        SupportTicketAttachment.message_id.is_not(None),
        SupportTicketAttachment.expires_at.is_(None),
    ))
    if item is None:
        raise HTTPException(404, "Support attachment not found.")
    return item


@router.post("/support/tickets/{ticket_id}/attachments", status_code=201)
def user_upload_attachment(
    ticket_id: UUID,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ticket = _owned(db, user, ticket_id, True)
    try:
        return _store_support_attachment(db, ticket, user, file)
    finally:
        file.file.close()


@router.post("/admin/support/tickets/{ticket_id}/attachments", status_code=201)
def admin_upload_attachment(
    ticket_id: UUID,
    file: UploadFile = File(...),
    actor: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    ticket = _admin(db, ticket_id, True)
    try:
        return _store_support_attachment(db, ticket, actor, file)
    finally:
        file.file.close()


@router.get("/support/tickets/{ticket_id}/attachments/{attachment_id}")
def user_download_attachment(
    ticket_id: UUID, attachment_id: UUID,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    ticket = _owned(db, user, ticket_id)
    return _attachment_response(_find_attached_file(db, ticket, attachment_id), ticket)


@router.get("/admin/support/tickets/{ticket_id}/attachments/{attachment_id}")
def admin_download_attachment(
    ticket_id: UUID, attachment_id: UUID,
    actor: User = Depends(require_platform_admin), db: Session = Depends(get_db),
):
    ticket = _admin(db, ticket_id)
    item = _find_attached_file(db, ticket, attachment_id)
    response = _attachment_response(item, ticket)
    record_audit_log(
        db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.attachment_downloaded_by_platform_admin",
        resource_type="support_ticket_attachment", resource_id=item.id,
        new_value={"ticket_id": str(ticket.id), "filename": item.filename},
    )
    db.commit()
    return response


def _delete_pending_attachment(
    db: Session, ticket: SupportTicket, actor: User, attachment_id: UUID
) -> None:
    item = db.scalar(select(SupportTicketAttachment).where(
        SupportTicketAttachment.id == attachment_id,
        SupportTicketAttachment.organization_id == ticket.organization_id,
        SupportTicketAttachment.ticket_id == ticket.id,
        SupportTicketAttachment.uploaded_by_user_id == actor.id,
        SupportTicketAttachment.message_id.is_(None),
    ).with_for_update())
    if item is None:
        raise HTTPException(404, "Pending attachment not found.")
    record_audit_log(
        db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.pending_attachment_removed", resource_type="support_ticket_attachment",
        resource_id=item.id,
    )
    attachment_id = item.id
    db.delete(item)
    db.commit()
    _remove_attachment_files(ticket.organization_id, ticket.user_id, [attachment_id])


@router.delete("/support/tickets/{ticket_id}/attachments/{attachment_id}", status_code=204)
def user_remove_pending_attachment(
    ticket_id: UUID, attachment_id: UUID,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    ticket = _owned(db, user, ticket_id, True)
    _delete_pending_attachment(db, ticket, user, attachment_id)
    return Response(status_code=204)


@router.delete("/admin/support/tickets/{ticket_id}/attachments/{attachment_id}", status_code=204)
def admin_remove_pending_attachment(
    ticket_id: UUID, attachment_id: UUID,
    actor: User = Depends(require_platform_admin), db: Session = Depends(get_db),
):
    ticket = _admin(db, ticket_id, True)
    _delete_pending_attachment(db, ticket, actor, attachment_id)
    return Response(status_code=204)


class SupportAnswer(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(min_length=1, max_length=4000)
    language: str = Field(pattern="^(fa|en)$")


class VacationSettings(BaseModel):
    policy_id: UUID | None = None
    enabled: bool
    answers: list[SupportAnswer] = Field(max_length=200)


@router.get("/admin/support/vacation")
def vacation_settings(actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return dict(db.execute(text("SELECT enabled, answers, policy_id, generation FROM support_vacation WHERE id=1")).mappings().one())


@router.put("/admin/support/vacation")
def save_vacation(payload: VacationSettings, actor: User = Depends(require_platform_admin),
                  db: Session = Depends(get_db)):
    from app.models.ai_center import AIRoutingPolicy
    if payload.policy_id is not None:
        policy = db.get(AIRoutingPolicy, payload.policy_id)
        if policy is None or policy.organization_id != actor.organization_id:
            raise HTTPException(422, "Choose a routing policy from your administrator organization.")
    db.execute(text("UPDATE support_vacation SET generation=generation+1, policy_id=:policy_id, enabled=:enabled, answers=CAST(:answers AS json) WHERE id=1"),
               {"policy_id": payload.policy_id, "enabled": payload.enabled, "answers": json.dumps([a.model_dump() for a in payload.answers])})
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
                     action="support.vacation_updated", resource_type="support_vacation",
                     resource_id=None,
                     new_value={"enabled": payload.enabled, "answer_count": len(payload.answers)})
    db.commit()
    return payload


def _vacation_reply(db: Session, ticket: SupportTicket, message: SupportTicketMessage) -> dict | None:
    config = db.execute(
        text("SELECT enabled, answers, policy_id, generation FROM support_vacation WHERE id=1 FOR SHARE")
    ).mappings().one()

    # Clear abandoned placeholders from older turns before creating a new one.
    from app.services.support_dialogue import handoff_message, pending_message

    stale_placeholders = db.scalars(
        select(SupportTicketMessage).where(
            SupportTicketMessage.organization_id == ticket.organization_id,
            SupportTicketMessage.ticket_id == ticket.id,
            SupportTicketMessage.author_kind == "assistant",
            SupportTicketMessage.body.in_([pending_message("fa"), pending_message("en")]),
        )
    ).all()
    for placeholder in stale_placeholders:
        db.delete(placeholder)

    if not config["enabled"]:
        return None

    def normalize(value: str) -> str:
        value = unicodedata.normalize("NFKC", value).casefold().replace("ي", "ی").replace("ك", "ک")
        return " ".join(re.findall(r"\w+", value))

    query = normalize(message.body)
    matches = {
        row["answer"]
        for row in config["answers"]
        if row["language"] == ticket.language and query and normalize(row["question"]) == query
    }
    if len(matches) == 1:
        reply = SupportTicketMessage(
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            author_kind="assistant",
            source="dashboard",
            body=next(iter(matches)),
        )
        db.add(reply)
        db.flush()
        ticket.last_message_at = datetime.now(timezone.utc)
        ticket.status = "waiting_on_user"
        email_campaign_service.enqueue_support_message(db, ticket=ticket, message=reply)
        return None

    if config["policy_id"]:
        placeholder = SupportTicketMessage(
            organization_id=ticket.organization_id,
            ticket_id=ticket.id,
            author_kind="assistant",
            source="dashboard",
            body=pending_message(ticket.language),
        )
        db.add(placeholder)
        db.flush()
        return {
            "ticket_id": str(ticket.id),
            "user_message_id": str(message.id),
            "assistant_message_id": str(placeholder.id),
            "generation": int(config["generation"]),
            "policy_id": str(config["policy_id"]),
        }

    reply = SupportTicketMessage(
        organization_id=ticket.organization_id,
        ticket_id=ticket.id,
        author_kind="assistant",
        source="dashboard",
        body=handoff_message(ticket.language),
    )
    db.add(reply)
    db.flush()
    ticket.last_message_at = datetime.now(timezone.utc)
    ticket.status = "waiting_on_admin"
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=reply)
    return None

@router.get("/support/assistant-status")
def assistant_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Expose only the user-facing availability state, never policy or answer data."""
    row = db.execute(
        text("SELECT enabled, policy_id FROM support_vacation WHERE id=1")
    ).mappings().one_or_none()
    enabled = bool(row and row["enabled"])
    return {"enabled": enabled, "ai_assistant_enabled": bool(enabled and row["policy_id"])}


@router.get("/support/tickets", response_model=Page[dict])
def my_tickets(p: PaginationParams = Depends(), sort: SortParams = Depends(), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    where = (SupportTicket.organization_id == user.organization_id, SupportTicket.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(SupportTicket).where(*where)) or 0
    stmt = apply_sort(select(SupportTicket).where(*where), SupportTicket, sort, "last_message_at")
    rows = db.scalars(stmt.limit(p.limit).offset(p.offset)).all()
    return Page(items=[_out(x) for x in rows], total=total, limit=p.limit, offset=p.offset)


@router.post("/support/tickets", status_code=201)
def create_ticket(payload: TicketCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    ticket = SupportTicket(organization_id=user.organization_id, user_id=user.id,
        subject=payload.subject.strip(), category=payload.category, priority=payload.priority,
        status="waiting_on_admin", language=payload.language, last_message_at=now)
    db.add(ticket)
    db.flush()
    row = SupportTicketMessage(organization_id=user.organization_id, ticket_id=ticket.id,
        author_user_id=user.id, author_kind="user", source="dashboard", body=payload.message.strip())
    db.add(row)
    db.flush()
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
    dialogue = _vacation_reply(db, ticket, row)
    db.commit()
    if dialogue:
        _kick_support_dialogue(db, dialogue)
    _kick_email_outbox()
    db.refresh(ticket)
    return {**_out(ticket), "messages": [_msg(row)]}


def _transcript(db: Session, ticket: SupportTicket, p: PaginationParams, admin: bool = False):
    total = db.scalar(select(func.count()).select_from(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.organization_id == ticket.organization_id)) or 0
    rows = db.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.organization_id == ticket.organization_id)
        .options(selectinload(SupportTicketMessage.attachments))
        .order_by(SupportTicketMessage.created_at.desc(), SupportTicketMessage.id.desc())
        .limit(p.limit).offset(p.offset)).all()
    rows.reverse()
    return {"messages": [_msg(x, admin=admin) for x in rows], "message_total": total, "limit": p.limit, "offset": p.offset}


@router.get("/support/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, p: PaginationParams = Depends(), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id)
    return {**_out(ticket), **_transcript(db, ticket, p)}


@router.post("/support/tickets/{ticket_id}/messages", status_code=201)
def user_reply(ticket_id: UUID, payload: MessageCreate, user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id, True)
    row = _append(db, ticket, user, "user", payload.body, attachment_ids=payload.attachment_ids)
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
    dialogue = _vacation_reply(db, ticket, row)
    db.commit()
    if dialogue:
        _kick_support_dialogue(db, dialogue)
    _kick_email_outbox()
    db.refresh(row)
    return _msg(row)


@router.post("/support/tickets/{ticket_id}/close")
def user_close(ticket_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id, True)
    if ticket.status == "closed":
        return _out(ticket)
    if ticket.status != "waiting_on_user":
        raise HTTPException(
            status_code=409,
            detail="A support reply is required before you can close this conversation.",
        )
    previous_status = ticket.status
    ticket.status = "closed"
    ticket.closed_at = datetime.now(timezone.utc)
    record_audit_log(
        db, organization_id=ticket.organization_id, user_id=user.id,
        action="support_ticket.closed_by_owner", resource_type="support_ticket", resource_id=ticket.id,
        old_value={"status": previous_status}, new_value={"status": "closed"},
    )
    db.commit()
    db.refresh(ticket)
    return _out(ticket)


@router.delete("/support/tickets/{ticket_id}", status_code=204)
def user_delete_ticket(ticket_id: UUID, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    """Delete the caller's own support ticket and its private attachment files."""
    ticket = _owned(db, user, ticket_id, True)
    attachment_ids = list(db.scalars(select(SupportTicketAttachment.id).where(
        SupportTicketAttachment.organization_id == ticket.organization_id,
        SupportTicketAttachment.ticket_id == ticket.id,
    )).all())
    organization_id, owner_id = ticket.organization_id, ticket.user_id
    email_campaign_service.scrub_support_ticket_notifications(db, ticket)
    record_audit_log(db, organization_id=organization_id, user_id=user.id,
                     action="support_ticket.deleted_by_owner", resource_type="support_ticket",
                     resource_id=ticket.id)
    db.delete(ticket)
    db.commit()
    _remove_attachment_files(organization_id, owner_id, attachment_ids)
    return Response(status_code=204)


@router.get("/admin/support/tickets", response_model=Page[dict])
def admin_queue(p: PaginationParams = Depends(), status_filter: str | None = Query(None, alias="status"),
                search: str | None = Query(None, max_length=320), user_id: UUID | None = None,
                sort: SortParams = Depends(), actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    where = []
    if status_filter:
        if status_filter not in _STATUSES:
            raise HTTPException(422, "Unsupported ticket status.")
        where.append(SupportTicket.status == status_filter)
    if user_id:
        where.append(SupportTicket.user_id == user_id)
    if search:
        like = f"%{search.strip()}%"
        where.append(or_(SupportTicket.subject.ilike(like), SupportTicket.id.cast(String).ilike(like)))
    total = db.scalar(select(func.count()).select_from(SupportTicket).where(*where)) or 0
    stmt = apply_sort(select(SupportTicket).where(*where), SupportTicket, sort, "last_message_at")
    rows = db.scalars(stmt.limit(p.limit).offset(p.offset)).all()
    items = []
    for ticket in rows:
        owner = db.get(User, ticket.user_id)
        data = _out(ticket, True)
        data["user"] = {"name": owner.name, "email": owner.email} if owner else None
        items.append(data)
    for org in {x.organization_id for x in rows}:
        record_audit_log(db, organization_id=org, user_id=actor.id,
            action="support_ticket.admin_queue_read", resource_type="support_ticket_queue", resource_id=None)
    if rows:
        db.commit()
    return Page(items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/admin/support/tickets/{ticket_id}")
def admin_get(ticket_id: UUID, p: PaginationParams = Depends(),
              actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id)
    owner = db.get(User, ticket.user_id)
    record_audit_log(db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.admin_transcript_read", resource_type="support_ticket", resource_id=ticket.id)
    db.commit()
    return {**_out(ticket, True), "user": {"name": owner.name, "email": owner.email} if owner else None,
            **_transcript(db, ticket, p, admin=True)}


@router.post("/admin/support/tickets/{ticket_id}/messages", status_code=201)
def admin_reply(ticket_id: UUID, payload: MessageCreate,
                actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id, True)
    row = _append(db, ticket, actor, "platform_admin", payload.body, attachment_ids=payload.attachment_ids)
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
    from app.services import support_channel_service
    channel_queued = support_channel_service.enqueue_admin_reply(db, ticket, row)
    record_audit_log(db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.admin_replied", resource_type="support_ticket", resource_id=ticket.id)
    db.commit()
    _kick_email_outbox()
    if channel_queued:
        _kick_channel_outbox()
    db.refresh(row)
    return {**_msg(row, admin=True), "channel_delivery": "queued" if channel_queued else None}


@router.patch("/admin/support/tickets/{ticket_id}")
def admin_update(ticket_id: UUID, payload: TicketPatch,
                 actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id, True)
    ticket.status = payload.status
    if payload.priority:
        ticket.priority = payload.priority
    ticket.closed_at = datetime.now(timezone.utc) if payload.status == "closed" else None
    record_audit_log(db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.admin_state_changed", resource_type="support_ticket", resource_id=ticket.id,
        new_value={"status": ticket.status, "priority": ticket.priority})
    db.commit()
    db.refresh(ticket)
    return _out(ticket, True)


@router.delete("/admin/support/tickets/{ticket_id}/messages/{message_id}", status_code=204)
def admin_delete_message(ticket_id: UUID, message_id: UUID, actor: User = Depends(require_platform_admin),
                         db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id, True)
    message = db.scalar(select(SupportTicketMessage).where(
        SupportTicketMessage.id == message_id, SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.organization_id == ticket.organization_id).with_for_update())
    if message is None:
        raise HTTPException(404, "Message not found.")
    attachment_ids = [item.id for item in message.attachments]
    org_id, owner_id = ticket.organization_id, ticket.user_id
    email_campaign_service.scrub_support_ticket_notifications(db, ticket, message_id=message.id)
    record_audit_log(db, organization_id=org_id, user_id=actor.id, action="support_message.deleted",
                     resource_type="support_ticket_message", resource_id=message.id)
    db.delete(message)
    db.commit()
    _remove_attachment_files(org_id, owner_id, attachment_ids)
    return Response(status_code=204)


@router.delete("/admin/support/tickets/{ticket_id}", status_code=204)
def admin_delete(ticket_id: UUID, actor: User = Depends(require_platform_admin),
                 db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id, True)
    record_audit_log(db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.deleted_by_platform_admin", resource_type="support_ticket", resource_id=ticket.id)
    attachment_ids = list(db.scalars(select(SupportTicketAttachment.id).where(
        SupportTicketAttachment.organization_id == ticket.organization_id,
        SupportTicketAttachment.ticket_id == ticket.id,
    )).all())
    organization_id, owner_id = ticket.organization_id, ticket.user_id
    email_campaign_service.scrub_support_ticket_notifications(db, ticket)
    db.delete(ticket)
    db.commit()
    _remove_attachment_files(organization_id, owner_id, attachment_ids)
    return Response(status_code=204)


@router.post("/support/inbound/email", status_code=201)
def inbound_email(payload: InboundEmail, x_aiol_inbound_token: str | None = Header(None),
                  db: Session = Depends(get_db)):
    secret = settings.INBOUND_EMAIL_WEBHOOK_SECRET
    if not secret or not x_aiol_inbound_token or not hmac.compare_digest(
            secret.get_secret_value(), x_aiol_inbound_token):
        raise HTTPException(401, "Inbound email is not configured or webhook token is invalid.")
    support_domain = (settings.SUPPORT_EMAIL or "").rsplit("@", 1)[-1].strip().casefold()
    local_part, separator, recipient_domain = str(payload.to).rpartition("@")
    local = local_part.split("+", 1)
    if (not support_domain or not separator or recipient_domain.casefold() != support_domain
            or len(local) != 2 or local[0].casefold() != "support"):
        raise HTTPException(422, "Recipient must use support+<ticket UUID>@ the configured support domain.")
    try:
        ticket_id = UUID(local[1])
    except ValueError:
        raise HTTPException(422, "Ticket recipient address is invalid.")
    message_id = payload.message_id.strip()
    if not message_id or "\r" in message_id or "\n" in message_id:
        raise HTTPException(422, "The inbound Message-ID is invalid.")
    previous = db.scalar(select(SupportTicketMessage).where(
        SupportTicketMessage.provider == "webhook",
        SupportTicketMessage.external_message_id == message_id,
    ))
    if previous is not None:
        if previous.ticket_id != ticket_id:
            raise HTTPException(409, "This inbound message was already recorded on another ticket.")
        return _msg(previous)
    ticket = db.scalar(select(SupportTicket).where(SupportTicket.id == ticket_id).with_for_update())
    if ticket is None:
        raise HTTPException(404, "Support conversation not found.")
    owner = db.get(User, ticket.user_id)
    if not owner or owner.email.casefold() != str(payload.from_email).casefold():
        raise HTTPException(403, "Inbound sender must match the ticket owner's account email.")
    row = _append(db, ticket, owner, "user", payload.text, source="email",
        provider="webhook", external_id=message_id)
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
    record_audit_log(db, organization_id=ticket.organization_id, user_id=owner.id,
        action="support_ticket.email_reply_received", resource_type="support_ticket", resource_id=ticket.id)
    db.commit()
    _kick_email_outbox()
    db.refresh(row)
    return _msg(row)

@router.get("/admin/support/users/{user_id}/knowledge/{knowledge_id}/export/{format}")
def admin_knowledge_export(user_id: UUID, knowledge_id: UUID, format: str,
                           actor: User = Depends(require_platform_admin),
                           db: Session = Depends(get_db)):
    """Download a selected user's canonical knowledge in Markdown, JSON or JSON-LD."""
    if format not in {"markdown", "json", "jsonld"}:
        raise HTTPException(422, "Supported formats are markdown, json and jsonld.")
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found.")
    from app.services import knowledge_representation, knowledge_service
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=target.organization_id, user_id=target.id)
    if format == "markdown":
        data = knowledge_representation.to_markdown(
            db, knowledge_object_id=knowledge_id, organization_id=target.organization_id)
        if data is None:
            raise HTTPException(404, "Knowledge object not found.")
        response = PlainTextResponse(data, media_type="text/markdown; charset=utf-8",
                                     headers={"Content-Disposition": f'attachment; filename="{knowledge_id}.md"'})
    else:
        render = knowledge_representation.to_json if format == "json" else knowledge_representation.to_json_ld
        data = render(db, knowledge_object_id=knowledge_id, organization_id=target.organization_id)
        if data is None:
            raise HTTPException(404, "Knowledge object not found.")
        if format == "jsonld":
            response = Response(content=json.dumps(data, ensure_ascii=False), media_type="application/ld+json",
                                headers={"Content-Disposition": f'attachment; filename="{knowledge_id}.jsonld"'})
        else:
            response = JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{knowledge_id}.json"'})
    record_audit_log(db, organization_id=target.organization_id, user_id=actor.id,
        action="knowledge.exported_by_platform_admin", resource_type="knowledge_object",
        resource_id=knowledge_id, new_value={"format": format, "target_user_id": str(target.id)})
    db.commit()
    return response

@router.get("/users/me/backup.zip")
def download_my_backup(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Create a private, owner-scoped ZIP backup of this user's account data."""
    from app.services.account_backup_service import build_account_backup
    from app.services.audit import record_audit_log
    spool = SpooledTemporaryFile(max_size=24 * 1024 * 1024, mode="w+b")
    try:
        build_account_backup(db, user, spool)
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
            action="account.backup_exported", resource_type="account_backup", resource_id=None)
        db.commit()
        spool.seek(0)
    except Exception:
        spool.close()
        raise
    def chunks():
        try:
            while True:
                data = spool.read(1024 * 1024)
                if not data:
                    break
                yield data
        finally:
            spool.close()
    return StreamingResponse(chunks(), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="aiol-account-{user.id}.zip"',
                 "Cache-Control": "private, no-store"})


@router.get("/admin/support/users/{user_id}/backup.zip")
def download_user_backup(user_id: UUID, actor: User = Depends(require_platform_admin),
                         db: Session = Depends(get_db)):
    """Platform-admin backup for the selected account; the access is audit logged."""
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found.")
    from app.services.account_backup_service import build_account_backup
    spool = SpooledTemporaryFile(max_size=24 * 1024 * 1024, mode="w+b")
    try:
        build_account_backup(db, target, spool)
        record_audit_log(db, organization_id=target.organization_id, user_id=actor.id,
            action="account.backup_exported_by_platform_admin", resource_type="account_backup",
            resource_id=target.id)
        db.commit()
        spool.seek(0)
    except Exception:
        spool.close()
        raise
    def chunks():
        try:
            while True:
                data = spool.read(1024 * 1024)
                if not data:
                    break
                yield data
        finally:
            spool.close()
    return StreamingResponse(chunks(), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="aiol-account-{target.id}.zip"',
                 "Cache-Control": "private, no-store"})


def _restore_backup_upload(file: UploadFile, target: User, actor: User, db: Session, *, admin: bool) -> dict:
    from app.services.account_backup_service import BackupRestoreError, restore_account_backup

    max_bytes = 512 * 1024 * 1024
    try:
        payload = file.file.read(max_bytes + 1)
    finally:
        file.file.close()
    if len(payload) > max_bytes:
        raise HTTPException(413, "Account backup ZIP must be 512 MiB or smaller.")
    try:
        result = restore_account_backup(db, target, payload)
        record_audit_log(
            db,
            organization_id=target.organization_id,
            user_id=actor.id,
            action="account.backup_restored_by_platform_admin" if admin else "account.backup_restored",
            resource_type="account_backup",
            resource_id=target.id,
            new_value={key: result[key] for key in (
                "strategy", "records_restored", "records_skipped", "tables_restored",
                "original_files_restored", "support_attachments_restored",
            )},
        )
        db.commit()
        return result
    except BackupRestoreError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from None
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception("Account backup restore failed.")
        raise HTTPException(422, "The backup could not be restored; database changes were rolled back.") from None


@router.post("/users/me/backup/restore")
def restore_my_backup(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _restore_backup_upload(file, user, user, db, admin=False)


@router.post("/admin/support/users/{user_id}/backup/restore")
def restore_user_backup(
    user_id: UUID,
    file: UploadFile = File(...),
    actor: User = Depends(require_platform_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found.")
    return _restore_backup_upload(file, target, actor, db, admin=True)

