"""Customer support inbox: persistent user/admin conversations with ticket workflow."""
from __future__ import annotations

import hmac
import json
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from tempfile import SpooledTemporaryFile
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import String, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.support_ticket import SupportTicket, SupportTicketMessage
from app.models.user import User
from app.schemas.common import Page, PaginationParams
from app.security.dependencies import get_current_user, require_platform_admin
from app.services.audit import record_audit_log
from app.services import email_campaign_service

router = APIRouter(tags=["support"])
_STATUSES = {"open", "waiting_on_user", "waiting_on_admin", "closed"}


def _kick_email_outbox() -> None:
    try:
        from app.workers.tasks import dispatch_email_outbox
        dispatch_email_outbox.delay()
    except Exception:  # noqa: BLE001
        # The durable outbox is picked up by the periodic worker.
        pass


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

    model_config = {"extra": "forbid"}


class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=8000)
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


def _msg(row: SupportTicketMessage) -> dict:
    return {"id": str(row.id), "ticket_id": str(row.ticket_id), "author_kind": row.author_kind,
            "source": row.source, "provider": row.provider, "body": row.body,
            "created_at": row.created_at.isoformat()}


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
            source: str = "dashboard", provider: str | None = None, external_id: str | None = None):
    body = body.strip()
    if not body:
        raise HTTPException(422, "Message cannot be blank.")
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
    return row


@router.get("/support/tickets", response_model=Page[dict])
def my_tickets(p: PaginationParams = Depends(), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    where = (SupportTicket.organization_id == user.organization_id, SupportTicket.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(SupportTicket).where(*where)) or 0
    rows = db.scalars(select(SupportTicket).where(*where).order_by(
        SupportTicket.last_message_at.desc(), SupportTicket.id.desc()).limit(p.limit).offset(p.offset)).all()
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
    db.commit()
    _kick_email_outbox()
    db.refresh(ticket)
    return {**_out(ticket), "messages": [_msg(row)]}


def _transcript(db: Session, ticket: SupportTicket, p: PaginationParams):
    total = db.scalar(select(func.count()).select_from(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.organization_id == ticket.organization_id)) or 0
    rows = db.scalars(select(SupportTicketMessage).where(
        SupportTicketMessage.ticket_id == ticket.id,
        SupportTicketMessage.organization_id == ticket.organization_id)
        .order_by(SupportTicketMessage.created_at.desc(), SupportTicketMessage.id.desc())
        .limit(p.limit).offset(p.offset)).all()
    rows.reverse()
    return {"messages": [_msg(x) for x in rows], "message_total": total, "limit": p.limit, "offset": p.offset}


@router.get("/support/tickets/{ticket_id}")
def get_ticket(ticket_id: UUID, p: PaginationParams = Depends(), user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id)
    return {**_out(ticket), **_transcript(db, ticket, p)}


@router.post("/support/tickets/{ticket_id}/messages", status_code=201)
def user_reply(ticket_id: UUID, payload: MessageCreate, user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id, True)
    row = _append(db, ticket, user, "user", payload.body)
    email_campaign_service.enqueue_support_message(db, ticket=ticket, message=row)
    db.commit()
    _kick_email_outbox()
    db.refresh(row)
    return _msg(row)


@router.post("/support/tickets/{ticket_id}/close")
def user_close(ticket_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id, True)
    ticket.status = "closed"
    ticket.closed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(ticket)
    return _out(ticket)


@router.delete("/support/tickets/{ticket_id}", status_code=204)
def user_delete(ticket_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ticket = _owned(db, user, ticket_id, True)
    record_audit_log(db, organization_id=ticket.organization_id, user_id=user.id,
        action="support_ticket.deleted_by_owner", resource_type="support_ticket", resource_id=ticket.id)
    db.delete(ticket)
    db.commit()
    return Response(status_code=204)


@router.get("/admin/support/tickets", response_model=Page[dict])
def admin_queue(p: PaginationParams = Depends(), status_filter: str | None = Query(None, alias="status"),
                search: str | None = Query(None, max_length=320), user_id: UUID | None = None,
                actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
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
    rows = db.scalars(select(SupportTicket).where(*where).order_by(
        SupportTicket.last_message_at.asc(), SupportTicket.id.asc()).limit(p.limit).offset(p.offset)).all()
    items = []
    for ticket in rows:
        owner = db.get(User, ticket.user_id)
        data = _out(ticket, True)
        data["user"] = {"name": owner.name, "email": owner.email} if owner else None
        items.append(data)
    for org in {x.organization_id for x in rows}:
        record_audit_log(db, organization_id=org, user_id=actor.id,
            action="support_ticket.admin_queue_read", resource_type="support_ticket_queue")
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
            **_transcript(db, ticket, p)}


@router.post("/admin/support/tickets/{ticket_id}/messages", status_code=201)
def admin_reply(ticket_id: UUID, payload: MessageCreate,
                actor: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id, True)
    row = _append(db, ticket, actor, "platform_admin", payload.body)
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
    return {**_msg(row), "channel_delivery": "queued" if channel_queued else None}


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


@router.delete("/admin/support/tickets/{ticket_id}", status_code=204)
def admin_delete(ticket_id: UUID, actor: User = Depends(require_platform_admin),
                 db: Session = Depends(get_db)):
    ticket = _admin(db, ticket_id, True)
    record_audit_log(db, organization_id=ticket.organization_id, user_id=actor.id,
        action="support_ticket.deleted_by_platform_admin", resource_type="support_ticket", resource_id=ticket.id)
    db.delete(ticket)
    db.commit()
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
            action="account.backup_exported", resource_type="account_backup")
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
