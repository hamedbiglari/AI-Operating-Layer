"""Account-private support inbox and audited platform support access."""

from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.organization import Organization
from app.models.support_inbox import SupportMessage, SupportThread
from app.models.user import User
from app.schemas.common import Page, PaginationParams
from app.security.dependencies import get_current_user, require_platform_admin
from app.services.audit import record_audit_log

router = APIRouter(prefix="/support", tags=["support"])


class NewThread(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10000)
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("subject", "body")
    @classmethod
    def nonempty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Text cannot be blank")
        return value


class NewMessage(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    request_id: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("body")
    @classmethod
    def nonempty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Text cannot be blank")
        return value


class ThreadStatusIn(BaseModel):
    status: Literal["open", "closed"]


class ThreadRead(BaseModel):
    id: UUID
    subject: str
    status: str
    created_at: datetime
    updated_at: datetime
    last_message_at: datetime


class AdminThreadRead(ThreadRead):
    organization_id: UUID
    organization_name: str
    owner_user_id: UUID
    owner_name: str
    owner_email: str


class MessageRead(BaseModel):
    id: UUID
    author_kind: str
    body: str
    created_at: datetime


class ThreadDetail(BaseModel):
    thread: ThreadRead
    messages: Page[MessageRead]


class AdminThreadDetail(BaseModel):
    thread: AdminThreadRead
    messages: Page[MessageRead]


def _read_thread(thread: SupportThread) -> ThreadRead:
    return ThreadRead(id=thread.id, subject=thread.subject, status=thread.status,
                      created_at=thread.created_at, updated_at=thread.updated_at,
                      last_message_at=thread.last_message_at)


def _read_admin_thread(thread: SupportThread, owner: User, organization: Organization) -> AdminThreadRead:
    return AdminThreadRead(**_read_thread(thread).model_dump(), organization_id=thread.organization_id,
                           organization_name=organization.name, owner_user_id=owner.id,
                           owner_name=owner.name, owner_email=owner.email)


def _read_message(message: SupportMessage) -> MessageRead:
    return MessageRead(id=message.id, author_kind=message.author_kind, body=message.body,
                       created_at=message.created_at)


def _page_messages(db: Session, thread: SupportThread, page: PaginationParams) -> Page[MessageRead]:
    scope = SupportMessage.thread_id == thread.id, SupportMessage.organization_id == thread.organization_id
    total = db.scalar(select(func.count()).select_from(SupportMessage).where(*scope)) or 0
    rows = db.scalars(select(SupportMessage).where(*scope)
                      .order_by(SupportMessage.created_at, SupportMessage.id)
                      .limit(page.limit).offset(page.offset)).all()
    return Page(items=[_read_message(row) for row in rows], total=total,
                limit=page.limit, offset=page.offset)


def _owned_thread(db: Session, thread_id: UUID, actor: User, *, lock: bool = False) -> SupportThread:
    stmt = select(SupportThread).where(SupportThread.id == thread_id,
                                       SupportThread.owner_user_id == actor.id,
                                       SupportThread.organization_id == actor.organization_id)
    if lock:
        stmt = stmt.with_for_update()
    thread = db.scalar(stmt)
    if thread is None:
        raise HTTPException(status_code=404, detail="Support thread not found")
    return thread


def _admin_thread(db: Session, thread_id: UUID, *, lock: bool = False) -> SupportThread:
    thread = db.get(SupportThread, thread_id, with_for_update=lock)
    if thread is None:
        raise HTTPException(status_code=404, detail="Support thread not found")
    return thread


def _admin_audit(db: Session, actor: User, thread: SupportThread, action: str,
                 new_value: dict | None = None) -> None:
    record_audit_log(db, organization_id=thread.organization_id, user_id=actor.id,
                     action=action, resource_type="support_thread", resource_id=thread.id,
                     new_value=new_value)


def _search_term(q: str) -> str:
    # Treat wildcard characters literally, including those in a person's name.
    return "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.post("/threads", response_model=ThreadRead, status_code=status.HTTP_201_CREATED)
def create_thread(payload: NewThread, actor: User = Depends(get_current_user),
                  db: Session = Depends(get_db)) -> ThreadRead:
    # Serialize this user's new threads and daily limit across concurrent requests.
    db.scalar(select(User.id).where(User.id == actor.id).with_for_update())
    existing = db.scalar(select(SupportThread).where(SupportThread.owner_user_id == actor.id,
                                                      SupportThread.request_id == payload.request_id))
    if existing is not None:
        first = db.scalar(select(SupportMessage).where(SupportMessage.thread_id == existing.id,
                                                        SupportMessage.request_id == payload.request_id))
        if existing.subject != payload.subject or first is None or first.body != payload.body:
            raise HTTPException(status_code=409, detail="Request ID already used with different content")
        return _read_thread(existing)
    since = datetime.now(timezone.utc) - timedelta(days=1)
    count = db.scalar(select(func.count()).select_from(SupportThread).where(
        SupportThread.owner_user_id == actor.id, SupportThread.created_at >= since)) or 0
    if count >= 20:
        raise HTTPException(status_code=429, detail="Daily support thread limit reached")
    now = datetime.now(timezone.utc)
    thread = SupportThread(organization_id=actor.organization_id, owner_user_id=actor.id,
                           subject=payload.subject, status="open", last_message_at=now,
                           request_id=payload.request_id)
    db.add(thread)
    db.flush()
    db.add(SupportMessage(organization_id=thread.organization_id, thread_id=thread.id,
                          author_user_id=actor.id, author_kind="user", body=payload.body,
                          request_id=payload.request_id))
    record_audit_log(db, organization_id=thread.organization_id, user_id=actor.id,
                     action="support.thread_created", resource_type="support_thread", resource_id=thread.id)
    db.commit()
    return _read_thread(thread)


@router.get("/threads", response_model=Page[ThreadRead])
def list_threads(page: PaginationParams = Depends(), q: str = Query("", max_length=100),
                 actor: User = Depends(get_current_user),
                 db: Session = Depends(get_db)) -> Page[ThreadRead]:
    scope = [SupportThread.organization_id == actor.organization_id, SupportThread.owner_user_id == actor.id]
    if q.strip():
        scope.append(SupportThread.subject.ilike(_search_term(q), escape="\\"))
    total = db.scalar(select(func.count()).select_from(SupportThread).where(*scope)) or 0
    rows = db.scalars(select(SupportThread).where(*scope)
                      .order_by(SupportThread.last_message_at.desc(), SupportThread.id.desc())
                      .limit(page.limit).offset(page.offset)).all()
    return Page(items=[_read_thread(row) for row in rows], total=total,
                limit=page.limit, offset=page.offset)


@router.get("/threads/{thread_id}", response_model=ThreadDetail)
def get_thread(thread_id: UUID, page: PaginationParams = Depends(), actor: User = Depends(get_current_user),
               db: Session = Depends(get_db)) -> ThreadDetail:
    thread = _owned_thread(db, thread_id, actor)
    return ThreadDetail(thread=_read_thread(thread), messages=_page_messages(db, thread, page))


@router.post("/threads/{thread_id}/messages", response_model=MessageRead)
def reply(thread_id: UUID, payload: NewMessage, actor: User = Depends(get_current_user),
          db: Session = Depends(get_db)) -> MessageRead:
    db.scalar(select(User.id).where(User.id == actor.id).with_for_update())
    thread = _owned_thread(db, thread_id, actor, lock=True)
    previous = db.scalar(select(SupportMessage).where(SupportMessage.thread_id == thread.id,
                                                      SupportMessage.request_id == payload.request_id))
    if previous is not None:
        if previous.author_kind != "user" or previous.author_user_id != actor.id or previous.body != payload.body:
            raise HTTPException(status_code=409, detail="Request ID already used with different content")
        return _read_message(previous)
    if thread.status != "open":
        raise HTTPException(status_code=409, detail="Reopen the thread before replying")
    since = datetime.now(timezone.utc) - timedelta(days=1)
    count = db.scalar(select(func.count()).select_from(SupportMessage).where(
        SupportMessage.author_user_id == actor.id, SupportMessage.author_kind == "user",
        SupportMessage.created_at >= since)) or 0
    if count >= 100:
        raise HTTPException(status_code=429, detail="Daily support message limit reached")
    message = SupportMessage(organization_id=thread.organization_id, thread_id=thread.id,
                             author_user_id=actor.id, author_kind="user", body=payload.body,
                             request_id=payload.request_id)
    db.add(message)
    thread.last_message_at = datetime.now(timezone.utc)
    db.flush()
    record_audit_log(db, organization_id=thread.organization_id, user_id=actor.id,
                     action="support.user_replied", resource_type="support_thread", resource_id=thread.id,
                     new_value={"message_id": str(message.id)})
    db.commit()
    return _read_message(message)


@router.post("/threads/{thread_id}/status", response_model=ThreadRead)
def set_status(thread_id: UUID, payload: ThreadStatusIn, actor: User = Depends(get_current_user),
               db: Session = Depends(get_db)) -> ThreadRead:
    thread = _owned_thread(db, thread_id, actor, lock=True)
    if thread.status != payload.status:
        previous = thread.status
        thread.status = payload.status
        record_audit_log(db, organization_id=thread.organization_id, user_id=actor.id,
                         action="support.status_changed", resource_type="support_thread", resource_id=thread.id,
                         old_value={"status": previous}, new_value={"status": payload.status})
        db.commit()
    return _read_thread(thread)


@router.get("/admin/threads", response_model=Page[AdminThreadRead])
def admin_list_threads(page: PaginationParams = Depends(),
                       state: Literal["open", "closed"] | None = Query(None, alias="status"),
                       q: str = Query("", max_length=100),
                       actor: User = Depends(require_platform_admin),
                       db: Session = Depends(get_db)) -> Page[AdminThreadRead]:
    conditions = [SupportThread.status == state] if state else []
    if q.strip():
        term = _search_term(q)
        conditions.append(or_(SupportThread.subject.ilike(term, escape="\\"),
                              User.name.ilike(term, escape="\\"), User.email.ilike(term, escape="\\")))
    total = db.scalar(select(func.count()).select_from(SupportThread)
                      .join(User, User.id == SupportThread.owner_user_id).where(*conditions)) or 0
    rows = db.execute(select(SupportThread, User, Organization)
                      .join(User, User.id == SupportThread.owner_user_id)
                      .join(Organization, Organization.id == SupportThread.organization_id)
                      .where(*conditions).order_by(SupportThread.last_message_at.desc(), SupportThread.id.desc())
                      .limit(page.limit).offset(page.offset)).all()
    # Cross-tenant listing itself is an audited action, even when it returns zero rows.
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
                     action="support.admin_listed", resource_type="support_thread", resource_id=None,
                     new_value={"status": state, "q_used": bool(q.strip()), "offset": page.offset,
                                "limit": page.limit, "count": len(rows)})
    db.commit()
    return Page(items=[_read_admin_thread(*row) for row in rows], total=total,
                limit=page.limit, offset=page.offset)


@router.get("/admin/threads/{thread_id}", response_model=AdminThreadDetail)
def admin_get_thread(thread_id: UUID, page: PaginationParams = Depends(),
                     actor: User = Depends(require_platform_admin),
                     db: Session = Depends(get_db)) -> AdminThreadDetail:
    thread = _admin_thread(db, thread_id)
    owner = db.get(User, thread.owner_user_id)
    organization = db.get(Organization, thread.organization_id)
    messages = _page_messages(db, thread, page)
    _admin_audit(db, actor, thread, "support.admin_read")
    db.commit()
    return AdminThreadDetail(thread=_read_admin_thread(thread, owner, organization), messages=messages)


@router.post("/admin/threads/{thread_id}/messages", response_model=MessageRead)
def admin_reply(thread_id: UUID, payload: NewMessage, actor: User = Depends(require_platform_admin),
                db: Session = Depends(get_db)) -> MessageRead:
    thread = _admin_thread(db, thread_id, lock=True)
    previous = db.scalar(select(SupportMessage).where(SupportMessage.thread_id == thread.id,
                                                      SupportMessage.request_id == payload.request_id))
    if previous is not None:
        if (previous.author_kind != "platform_admin" or previous.author_user_id != actor.id
                or previous.body != payload.body):
            raise HTTPException(status_code=409, detail="Request ID already used with different content")
        return _read_message(previous)
    if thread.status != "open":
        raise HTTPException(status_code=409, detail="Reopen the thread before replying")
    message = SupportMessage(organization_id=thread.organization_id, thread_id=thread.id,
                             author_user_id=actor.id, author_kind="platform_admin", body=payload.body,
                             request_id=payload.request_id)
    db.add(message)
    thread.last_message_at = datetime.now(timezone.utc)
    db.flush()
    _admin_audit(db, actor, thread, "support.admin_replied", {"message_id": str(message.id)})
    db.commit()
    return _read_message(message)


@router.post("/admin/threads/{thread_id}/status", response_model=AdminThreadRead)
def admin_set_status(thread_id: UUID, payload: ThreadStatusIn,
                     actor: User = Depends(require_platform_admin),
                     db: Session = Depends(get_db)) -> AdminThreadRead:
    thread = _admin_thread(db, thread_id, lock=True)
    if thread.status != payload.status:
        previous = thread.status
        thread.status = payload.status
        record_audit_log(db, organization_id=thread.organization_id, user_id=actor.id,
                         action="support.admin_status_changed", resource_type="support_thread",
                         resource_id=thread.id, old_value={"status": previous},
                         new_value={"status": payload.status})
        db.commit()
    owner = db.get(User, thread.owner_user_id)
    organization = db.get(Organization, thread.organization_id)
    return _read_admin_thread(thread, owner, organization)
