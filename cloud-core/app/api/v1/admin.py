"""
Platform admin API: audited views and guarded actions across organizations, for platform administrators only.

Every route depends on `require_platform_admin` (a platform_admins row, read from the database on each
request). These are the only routes that do not filter by the caller's organization; each names what it reads.
Tenant routes are unchanged, so organization isolation everywhere else still holds. Each list is one query
(user counts come from one grouped subquery, never a call per row). Administrative writes are audited.
"""
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import File, Form, UploadFile, APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, EmailStr, Field, model_validator
from sqlalchemy import String, func, or_, select, update
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.ai_center import AIJob
from app.models.ai_execution import AIExecution
from app.models.auth_session import AuthSession
from app.models.audit_log import ArchivedAuditLog, AuditLog
from app.models.billing_wallet import (
    SETTLEMENT_RELEASE_NOTE, Payment, Wallet, WalletLedgerEntry, WalletReservation,
)
from app.models.enums import OrganizationStatus, SyncJobStatus, UserStatus
from app.models.organization import Organization
from app.models.platform_admin import PlatformAdmin as PlatformAdminGrant
from app.models.sync_job import SyncJob
from app.models.support_access_grant import SupportAccessGrant
from app.models.user import User
from app.schemas.common import Page, PaginationParams, SortParams, apply_sort
from app.schemas.organization import OrganizationRead
from app.schemas.user import UserRead
from app.security.dependencies import is_platform_admin, require_platform_admin
from app.services.audit import record_audit_log

router = APIRouter(prefix="/admin", tags=["platform-admin"])
PlatformAdmin = Depends(require_platform_admin)


def _archive_deadline(now: datetime) -> datetime:
    day = 28 if (now.month, now.day) == (2, 29) else now.day
    return now.replace(year=now.year + 1, day=day)


@router.delete("/ai-executions/{record_id}/error-message", status_code=204)
def archive_execution_error(record_id: UUID, actor: User = PlatformAdmin,
                            db: Session = Depends(get_db)) -> Response:
    execution = db.get(AIExecution, record_id, with_for_update=True)
    if execution is None:
        raise HTTPException(status_code=404, detail="AI execution not found")
    if execution.status == "running":
        raise HTTPException(status_code=409, detail="AI execution is still running")
    if execution.error_message is None:
        return Response(status_code=204)

    now = datetime.now(timezone.utc)
    purge_at = _archive_deadline(now)
    db.add(ArchivedAuditLog(
        id=execution.id, organization_id=execution.organization_id,
        record_kind="execution_error", archived_by=actor.id, archived_at=now, purge_at=purge_at,
        snapshot={"error_message": execution.error_message},
    ))
    db.flush()
    db.execute(update(AIExecution).where(AIExecution.id == execution.id).values(
        error_message=None, updated_at=AIExecution.updated_at,
    ))
    record_audit_log(db, organization_id=execution.organization_id, user_id=actor.id,
                     action="execution_error.archived", resource_type="ai_execution",
                     resource_id=execution.id, new_value={"purge_at": purge_at.isoformat()})
    db.commit()
    return Response(status_code=204)


@router.delete("/wallet-ledger/{record_id}/note", status_code=204)
def archive_wallet_note(record_id: UUID, actor: User = PlatformAdmin,
                        db: Session = Depends(get_db)) -> Response:
    entry = db.get(WalletLedgerEntry, record_id, with_for_update=True)
    if entry is None:
        raise HTTPException(status_code=404, detail="Ledger entry not found")
    if entry.note is None:
        return Response(status_code=204)
    if entry.entry_type == "release" and entry.note == SETTLEMENT_RELEASE_NOTE:
        raise HTTPException(status_code=409, detail="System ledger notes are retained")

    now = datetime.now(timezone.utc)
    purge_at = _archive_deadline(now)
    db.add(ArchivedAuditLog(
        id=entry.id, organization_id=entry.organization_id, record_kind="wallet_note",
        archived_by=actor.id, archived_at=now, purge_at=purge_at,
        snapshot={"note": entry.note},
    ))
    db.flush()
    db.execute(update(WalletLedgerEntry).where(WalletLedgerEntry.id == entry.id).values(
        note=None, updated_at=WalletLedgerEntry.updated_at,
    ))
    record_audit_log(db, organization_id=entry.organization_id, user_id=actor.id,
                     action="wallet_note.archived", resource_type="wallet_ledger", resource_id=entry.id,
                     new_value={"purge_at": purge_at.isoformat()})
    db.commit()
    return Response(status_code=204)


@router.delete("/audit-logs/{record_id}", status_code=204)
def archive_audit_log(record_id: UUID, actor: User = PlatformAdmin,
                      db: Session = Depends(get_db)) -> Response:
    record = db.get(AuditLog, record_id, with_for_update=True)
    if record is None:
        archive = db.get(ArchivedAuditLog, record_id)
        if archive is None or archive.record_kind != "audit_log":
            raise HTTPException(status_code=404, detail="Audit log not found")
        return Response(status_code=204)

    now = datetime.now(timezone.utc)
    # A leap-day request expires on February 28 in the following year.
    purge_at = _archive_deadline(now)
    db.add(ArchivedAuditLog(
        id=record.id, organization_id=record.organization_id,
        archived_by=actor.id, archived_at=now, purge_at=purge_at,
        snapshot={
            "user_id": str(record.user_id) if record.user_id else None,
            "action": record.action, "resource_type": record.resource_type,
            "resource_id": str(record.resource_id) if record.resource_id else None,
            "old_value": record.old_value, "new_value": record.new_value,
            "created_at": record.created_at.isoformat(), "updated_at": record.updated_at.isoformat(),
        },
    ))
    record_audit_log(db, organization_id=record.organization_id, user_id=actor.id,
                     action="audit_log.archived", resource_type="audit_log", resource_id=record.id,
                     new_value={"purge_at": purge_at.isoformat()})
    db.delete(record)
    db.commit()
    return Response(status_code=204)


class OverviewCount(BaseModel):
    total: int
    active: int


class AdminOverview(BaseModel):
    organizations: OverviewCount
    # users.active = distinct users with any audit-log entry in the last 30 days (there is no last-login column).
    users: OverviewCount
    # Background sync jobs that failed or were dead-lettered, and AI jobs that finished with failures, in 24 h.
    failed_sync_jobs_24h: int
    failed_ai_jobs_24h: int
    as_of: datetime


class AdminOrganization(OrganizationRead):
    user_count: int


class AdminUser(UserRead):
    organization_name: str
    is_platform_admin: bool = False
    support_access_active: bool = False
    email: EmailStr | None = None
    name: str | None = None


class GrantIn(BaseModel):
    """Who to grant: exactly one of user_id or email."""
    user_id: UUID | None = None
    email: EmailStr | None = None

    @model_validator(mode="after")
    def _one(self) -> "GrantIn":
        if (self.user_id is None) == (self.email is None):
            raise ValueError("Give exactly one of user_id or email.")
        return self


def _count(db: Session, stmt) -> int:
    return db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()


@router.get("/overview", response_model=AdminOverview)
def overview(_: User = PlatformAdmin, db: Session = Depends(get_db)) -> AdminOverview:
    now = datetime.now(timezone.utc)
    day, month = now - timedelta(hours=24), now - timedelta(days=30)
    return AdminOverview(
        organizations=OverviewCount(
            total=_count(db, select(Organization.id)),
            active=_count(db, select(Organization.id).where(Organization.status == OrganizationStatus.ACTIVE))),
        users=OverviewCount(
            total=_count(db, select(User.id)),
            active=_count(db, select(AuditLog.user_id).where(AuditLog.user_id.is_not(None),
                                                            AuditLog.created_at >= month).distinct())),
        failed_sync_jobs_24h=_count(db, select(SyncJob.id).where(
            SyncJob.status.in_((SyncJobStatus.FAILED, SyncJobStatus.DEAD_LETTER)), SyncJob.updated_at >= day)),
        failed_ai_jobs_24h=_count(db, select(AIJob.id).where(
            AIJob.status == "completed_with_failures", AIJob.updated_at >= day)),
        as_of=now,
    )


@router.get("/organizations", response_model=Page[AdminOrganization])
def list_organizations(p: PaginationParams = Depends(), sort: SortParams = Depends(), q: str | None = Query(default=None, max_length=200),
                       _: User = PlatformAdmin, db: Session = Depends(get_db)) -> Page[AdminOrganization]:
    users = select(User.organization_id, func.count(User.id).label("n")).group_by(User.organization_id).subquery()
    stmt = select(Organization, func.coalesce(users.c.n, 0)).outerjoin(users, users.c.organization_id == Organization.id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Organization.name.ilike(like), Organization.slug.ilike(like)))
    total = _count(db, stmt)
    stmt = apply_sort(stmt, Organization, sort, default_field="created_at")
    rows = db.execute(stmt.limit(p.limit).offset(p.offset)).all()
    items = [AdminOrganization(**OrganizationRead.model_validate(o).model_dump(), user_count=n) for o, n in rows]
    return Page[AdminOrganization](items=items, total=total, limit=p.limit, offset=p.offset)


def _admin_user(u: User, organization_name: str, grant_id: UUID | None = None,
                support_access_active: bool = False) -> AdminUser:
    payload = UserRead.model_validate(u).model_dump()
    # Account lists expose identifiers and grant state only. Profile fields are read
    # through the explicit, audited support endpoints below.
    payload["email"] = None
    payload["name"] = None
    return AdminUser(**payload, organization_name=organization_name,
                     is_platform_admin=grant_id is not None,
                     support_access_active=support_access_active)


def _users_stmt():
    # One query: user, organization, platform-admin role, and only the active-consent flag.
    now = datetime.now(timezone.utc)
    return (select(User, Organization.name, PlatformAdminGrant.id)
            .join(Organization, Organization.id == User.organization_id)
            .outerjoin(PlatformAdminGrant, PlatformAdminGrant.user_id == User.id)
            .add_columns(SupportAccessGrant.id)
            .outerjoin(SupportAccessGrant, (SupportAccessGrant.user_id == User.id)
                       & (SupportAccessGrant.organization_id == User.organization_id)
                       & SupportAccessGrant.revoked_at.is_(None)
                       & (SupportAccessGrant.expires_at > now)))


@router.get("/users", response_model=Page[AdminUser])
def list_users(p: PaginationParams = Depends(), sort: SortParams = Depends(), q: str | None = Query(default=None, max_length=200),
               status: UserStatus | None = None, include_deleted: bool = False, deleted_only: bool = False,
               _: User = PlatformAdmin, db: Session = Depends(get_db)) -> Page[AdminUser]:
    """Deleted users (V5-admin-trash) are left out unless include_deleted=true; deleted_only=true is the trash."""
    stmt = _users_stmt()
    if deleted_only:
        stmt = stmt.where(User.deleted_at.is_not(None))
    elif not include_deleted:
        stmt = stmt.where(User.deleted_at.is_(None))
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(Organization.name.ilike(like))
    if status is not None:
        stmt = stmt.where(User.status == status)
    total = _count(db, stmt)
    stmt = apply_sort(stmt, User, sort, default_field="created_at")
    rows = db.execute(stmt.limit(p.limit).offset(p.offset)).all()
    return Page[AdminUser](items=[_admin_user(u, n, g, support_id is not None)
                                  for u, n, g, support_id in rows],
                           total=total, limit=p.limit, offset=p.offset)


@router.get("/users/{user_id}", response_model=AdminUser)
def get_user(user_id: UUID, _: User = PlatformAdmin, db: Session = Depends(get_db)) -> AdminUser:
    row = db.execute(_users_stmt().where(User.id == user_id)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return _admin_user(row[0], row[1], row[2], row[3] is not None)


# --- Trash (V5-admin-trash, migration 0058) ----------------------------------------------------------------------
def _target(db: Session, user_id: UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> Response:
    """Move a user to the trash: they cannot sign in and leave the lists; nothing else changes. Refused (409) for
    yourself and for the last active owner of an organization. Deleting a deleted user changes nothing."""
    from app.models.enums import UserRole

    target = _target(db, user_id)
    if target.id == actor.id:
        raise HTTPException(status_code=409, detail="You cannot delete your own account.")
    if target.deleted_at is not None:
        return Response(status_code=204)
    if target.role == UserRole.OWNER and target.status == UserStatus.ACTIVE:
        owners = db.execute(select(func.count()).select_from(User).where(
            User.organization_id == target.organization_id, User.role == UserRole.OWNER,
            User.status == UserStatus.ACTIVE, User.deleted_at.is_(None))).scalar_one()
        if owners <= 1:
            raise HTTPException(status_code=409, detail="This is the last owner of its organization. Make another user owner first.")
    target.deleted_at = datetime.now(timezone.utc)
    target.deleted_by_id = actor.id
    record_audit_log(db, organization_id=target.organization_id, user_id=actor.id, action="user.deleted",
                     resource_type="user", resource_id=target.id)
    db.commit()
    return Response(status_code=204)


@router.post("/users/{user_id}/restore", response_model=AdminUser)
def restore_user(user_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> AdminUser:
    """Take a user out of the trash; they can sign in again. Restoring a user who is not deleted changes nothing."""
    target = _target(db, user_id)
    if target.deleted_at is not None:
        old = target.deleted_at.isoformat()
        target.deleted_at = None
        target.deleted_by_id = None
        record_audit_log(db, organization_id=target.organization_id, user_id=actor.id, action="user.restored",
                         resource_type="user", resource_id=target.id, old_value={"deleted_at": old})
        db.commit()
    return get_user(target.id, actor, db)


@router.delete("/users/{user_id}/purge", status_code=204)
def purge_user(user_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> Response:
    """Delete a user for good. Only from the trash (409 otherwise). Rows that point at the user follow the existing
    foreign keys; if one of them refuses, nothing is deleted and the answer is 409."""
    from sqlalchemy import delete
    from sqlalchemy.exc import IntegrityError

    target = _target(db, user_id)
    if target.deleted_at is None:
        raise HTTPException(status_code=409, detail="Move the user to the trash first.")
    org = target.organization_id
    db.expunge(target)
    try:
        db.execute(delete(User).where(User.id == user_id))
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Other records still point to this user, so it cannot be purged.") from None
    record_audit_log(db, organization_id=org, user_id=actor.id, action="user.purged", resource_type="user",
                     resource_id=user_id)
    db.commit()
    return Response(status_code=204)


@router.post("/grant", response_model=AdminUser)
def grant(body: GrantIn, actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> AdminUser:
    """Make a user a platform admin (V5-admin-grant). Idempotent: granting an admin again changes nothing."""
    where = User.id == body.user_id if body.user_id else func.lower(User.email) == str(body.email).lower()
    target = db.execute(select(User).where(where)).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if not is_platform_admin(db, target.id):
        db.add(PlatformAdminGrant(user_id=target.id, organization_id=target.organization_id))
        record_audit_log(db, organization_id=target.organization_id, user_id=actor.id, action="platform_admin.granted",
                         resource_type="user", resource_id=target.id, new_value={"granted_by": str(actor.id)})
        db.commit()
    return get_user(target.id, actor, db)


@router.delete("/grant/{user_id}", status_code=204)
def revoke(user_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> Response:
    """Remove a platform-admin grant. A platform admin cannot revoke their own, so nobody locks everyone out."""
    if user_id == actor.id:
        raise HTTPException(status_code=409, detail="You cannot revoke your own platform-admin grant.")
    row = db.execute(select(PlatformAdminGrant).where(PlatformAdminGrant.user_id == user_id)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="This user is not a platform admin.")
    record_audit_log(db, organization_id=row.organization_id, user_id=actor.id, action="platform_admin.revoked",
                     resource_type="user", resource_id=user_id, old_value={"granted_at": row.created_at.isoformat()})
    db.delete(row)
    db.commit()
    return Response(status_code=204)


def _require_support_consent(db: Session, *, user_id: UUID, actor: User, scope: str) -> SupportAccessGrant:
    now = datetime.now(timezone.utc)
    grant = db.scalar(select(SupportAccessGrant).where(
        SupportAccessGrant.user_id == user_id,
        SupportAccessGrant.revoked_at.is_(None),
        SupportAccessGrant.expires_at > now,
    ).with_for_update())
    if grant is None:
        raise HTTPException(status_code=403, detail="The user has not granted active support access.")
    grant.last_accessed_at = now
    record_audit_log(
        db, organization_id=grant.organization_id, user_id=actor.id,
        action=f"support_access.{scope}_read", resource_type="support_access_grant", resource_id=grant.id,
        new_value={"subject_user_id": str(user_id), "scope": scope},
    )
    return grant


@router.get("/support/consents")
def list_support_consents(p: PaginationParams = Depends(), q: str | None = Query(default=None, max_length=200),
                          actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> dict:
    """List only users with active consent; each returned profile access is audited."""
    now = datetime.now(timezone.utc)
    filters = [
        SupportAccessGrant.revoked_at.is_(None),
        SupportAccessGrant.expires_at > now,
        User.organization_id == SupportAccessGrant.organization_id,
        User.status == UserStatus.ACTIVE,
        User.deleted_at.is_(None),
    ]
    if q and q.strip():
        like = f"%{q.strip()}%"
        filters.append(or_(User.email.ilike(like), User.name.ilike(like), Organization.name.ilike(like)))
    count_stmt = select(SupportAccessGrant.id).join(User, User.id == SupportAccessGrant.user_id).join(
        Organization, Organization.id == SupportAccessGrant.organization_id,
    ).where(*filters)
    total = _count(db, count_stmt)
    rows = db.execute(select(SupportAccessGrant, User, Organization.name).join(
        User, User.id == SupportAccessGrant.user_id,
    ).join(Organization, Organization.id == SupportAccessGrant.organization_id).where(
        *filters
    ).order_by(SupportAccessGrant.expires_at, SupportAccessGrant.id)
      .limit(p.limit).offset(p.offset)).all()
    items = []
    for grant, user, organization_name in rows:
        grant.last_accessed_at = now
        record_audit_log(
            db, organization_id=grant.organization_id, user_id=actor.id,
            action="support_access.consent_list_read", resource_type="support_access_grant", resource_id=grant.id,
            new_value={"subject_user_id": str(user.id), "scope": "consented_profile_list"},
        )
        items.append({
            "user_id": str(user.id), "name": user.name, "email": user.email,
            "organization_id": str(user.organization_id), "organization_name": organization_name,
            "granted_at": grant.granted_at, "expires_at": grant.expires_at,
            "last_accessed_at": grant.last_accessed_at,
        })
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.get("/support/users/{user_id}/profile")
def get_support_profile(user_id: UUID, actor: User = PlatformAdmin,
                       db: Session = Depends(get_db)) -> dict:
    """View the user's account profile only while their short-lived consent is active."""
    consent = _require_support_consent(db, user_id=user_id, actor=actor, scope="profile")
    row = db.execute(select(User, Organization.name).join(
        Organization, Organization.id == User.organization_id,
    ).where(User.id == user_id, User.organization_id == consent.organization_id)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    user, organization_name = row
    result = {
        "user_id": str(user.id),
        "email": user.email,
        "name": user.name,
        "role": user.role.value,
        "status": user.status.value,
        "organization_id": str(user.organization_id),
        "organization_name": organization_name,
        "support_access_expires_at": consent.expires_at,
    }
    db.commit()
    return result


@router.get("/support/users/{user_id}/structure")
def get_support_structure(user_id: UUID, actor: User = PlatformAdmin,
                          db: Session = Depends(get_db)) -> dict:
    """Return aggregate library structure only; this route never selects user content."""
    consent = _require_support_consent(db, user_id=user_id, actor=actor, scope="structure")
    from app.models.claim import Claim
    from app.models.document import Document
    from app.models.evidence import Evidence
    from app.models.knowledge_object import KnowledgeObject
    from app.models.source import Source

    org_id = consent.organization_id
    owned_knowledge = select(KnowledgeObject.id).where(
        KnowledgeObject.organization_id == org_id,
        KnowledgeObject.owner_user_id == user_id,
    )
    owned_sources = select(Source.id).where(
        Source.organization_id == org_id,
        Source.owner_user_id == user_id,
    )
    counts = {
        "knowledge_objects": db.scalar(select(func.count()).select_from(KnowledgeObject).where(
            KnowledgeObject.organization_id == org_id, KnowledgeObject.owner_user_id == user_id,
        )) or 0,
        "sources": db.scalar(select(func.count()).select_from(Source).where(
            Source.organization_id == org_id, Source.owner_user_id == user_id,
        )) or 0,
        "documents": db.scalar(select(func.count()).select_from(Document).where(
            Document.organization_id == org_id, Document.source_id.in_(owned_sources),
        )) or 0,
        "claims": db.scalar(select(func.count()).select_from(Claim).where(
            Claim.organization_id == org_id, Claim.knowledge_object_id.in_(owned_knowledge),
        )) or 0,
        "evidence": db.scalar(select(func.count()).select_from(Evidence).where(
            Evidence.organization_id == org_id, Evidence.source_id.in_(owned_sources),
        )) or 0,
    }
    knowledge_status = dict(db.execute(select(KnowledgeObject.status, func.count()).where(
        KnowledgeObject.organization_id == org_id,
        KnowledgeObject.owner_user_id == user_id,
    ).group_by(KnowledgeObject.status)).all())
    source_status = dict(db.execute(select(Source.archived_at.is_not(None), func.count()).where(
        Source.organization_id == org_id,
        Source.owner_user_id == user_id,
    ).group_by(Source.archived_at.is_not(None))).all())
    result = {
        "user_id": str(user_id),
        "counts": counts,
        "knowledge_objects_by_status": {str(key.value): value for key, value in knowledge_status.items()},
        "sources_archived": int(source_status.get(True, 0)),
        "sources_active": int(source_status.get(False, 0)),
        "support_access_expires_at": consent.expires_at,
        "content_returned": False,
    }
    db.commit()
    return result


@router.get("/users/{owner_id}/documents")
def list_owner_documents(owner_id: UUID, q: str = Query("", max_length=200), actor: User = PlatformAdmin, db: Session = Depends(get_db),
                         offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    from app.models.document import Document
    from app.models.source import Source
    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    documents = db.scalars(select(Document).join(Source, Document.source_id == Source.id).where(
        Document.organization_id == owner.organization_id, Source.organization_id == owner.organization_id,
        Source.owner_user_id == owner.id, Source.archived_at.is_(None),
        or_(Document.title.ilike(f"%{q}%"), Source.title.ilike(f"%{q}%"))).order_by(Document.id).offset(offset).limit(limit)).all()
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.documents.list", resource_type="user", resource_id=owner.id,
                     new_value={"owner_user_id": str(owner.id), "count": len(documents)})
    db.commit()
    return [{"id": doc.id, "source_id": doc.source_id, "title": doc.title} for doc in documents]


@router.get("/users/{owner_id}/documents/{document_id}/original")
def download_owner_original(owner_id: UUID, document_id: UUID, actor: User = PlatformAdmin,
                            db: Session = Depends(get_db)) -> Response:
    from app.api.v1.documents import get_document_original
    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    response = get_document_original(document_id=document_id, current_user=owner, db=db)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.document.download", resource_type="document", resource_id=document_id,
                     new_value={"owner_user_id": str(owner.id), "owner_organization_id": str(owner.organization_id)})
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.post("/users/{owner_id}/documents", status_code=202)
async def upload_owner_document(owner_id: UUID, source_id: UUID = Form(...), file: UploadFile = File(...),
                                actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    from app.api.v1.documents import upload_document
    from app.models.source import Source
    owner = db.get(User, owner_id)
    source = db.get(Source, source_id)
    if owner is None or source is None or source.owner_user_id != owner.id or source.organization_id != owner.organization_id:
        raise HTTPException(404, "User source not found")
    if source.archived_at:
        raise HTTPException(409, "Restore the source before uploading")
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.document.upload_requested", resource_type="source", resource_id=source_id,
                     new_value={"owner_user_id": str(owner.id)})
    return await upload_document(source_id=source_id, file=file, title=None, language="en",
                                 ocr_languages="eng", enable_ocr=True, idempotency_key=None,
                                 current_user=owner, db=db)


# Owner-selected workspace access. All routes below require a platform-admin grant.

@router.get("/users/{owner_id}/backup")
def backup_owner_account(owner_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    """Create an owner-scoped snapshot bundle; credentials and authentication records are excluded."""
    from starlette.background import BackgroundTask
    from starlette.responses import StreamingResponse
    from app.services.account_backup_service import create_account_backup

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    archive, manifest = create_account_backup(db, owner)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.account_backup.created", resource_type="user", resource_id=owner.id,
                     new_value={"rows": manifest["row_count"], "tables": len(manifest["tables"]),
                                "files": len(manifest["files"]), "backup_version": manifest["version"]})
    db.commit()
    filename = f"aiol-account-{owner.id}-backup.zip"
    return StreamingResponse(iter(lambda: archive.read(1024 * 1024), b""), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        background=BackgroundTask(archive.close))


@router.post("/users/{owner_id}/backup/restore")
async def restore_owner_account(owner_id: UUID, file: UploadFile = File(...), mode: str = Form("merge"),
                                actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    """Restore a same-account snapshot by a guarded merge or exact replace of backup-managed rows."""
    from app.services.account_backup_service import restore_account_backup

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    result = restore_account_backup(db, owner, file.file, mode=mode)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.account_backup.restored", resource_type="user", resource_id=owner.id,
                     new_value={"rows": result["rows_restored"], "tables": result["tables_restored"],
                                "files": result["files_restored"], "mode": result["mode"]})
    db.commit()
    return result


@router.get("/users/lookup/search")
def search_users_for_admin(q: str = Query(..., min_length=1, max_length=320),
                           actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    query = q.strip()
    if not query:
        return []
    conditions = [User.email.ilike(f"%{query}%"), User.name.ilike(f"%{query}%")]
    try:
        conditions.append(User.id == UUID(query))
    except ValueError:
        pass
    rows = db.execute(select(User, Organization.name).join(
        Organization, Organization.id == User.organization_id
    ).where(or_(*conditions)).order_by(User.name, User.id).limit(25)).all()
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
                     action="admin.users.search", resource_type="user_directory",
                     resource_id=None, new_value={"query": query, "matches": len(rows)})
    db.commit()
    return [{"id": user.id, "name": user.name, "email": user.email, "role": user.role,
             "status": user.status, "organization_id": user.organization_id,
             "organization_name": organization_name, "deleted_at": user.deleted_at}
            for user, organization_name in rows]


@router.get("/users/{owner_id}/workspace")
def owner_workspace(owner_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    from app.models.ai_center import AIJob
    from app.models.conversation import Conversation
    from app.models.document import Document
    from app.models.knowledge_object import KnowledgeObject
    from app.models.source import Source

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    org_id = owner.organization_id
    sources = db.scalars(select(Source).where(Source.organization_id == org_id,
        Source.owner_user_id == owner.id).order_by(Source.updated_at.desc()).limit(500)).all()
    documents = db.execute(select(Document.id, Document.source_id, Document.title, Document.mime_type,
        Document.created_at).join(Source, Source.id == Document.source_id).where(
        Document.organization_id == org_id, Source.owner_user_id == owner.id
    ).order_by(Document.created_at.desc()).limit(500)).all()
    knowledge = db.scalars(select(KnowledgeObject).where(KnowledgeObject.organization_id == org_id,
        KnowledgeObject.owner_user_id == owner.id).order_by(KnowledgeObject.updated_at.desc()).limit(500)).all()
    jobs = db.scalars(select(AIJob).where(AIJob.organization_id == org_id,
        AIJob.created_by_user_id == owner.id, AIJob.chat_deleted_at.is_(None)
    ).order_by(AIJob.created_at.desc()).limit(200)).all()
    conversations = db.scalars(select(Conversation).where(Conversation.organization_id == org_id,
        Conversation.user_id == owner.id).order_by(Conversation.updated_at.desc()).limit(200)).all()
    record_audit_log(db, organization_id=org_id, user_id=actor.id, action="admin.user_workspace.read",
                     resource_type="user", resource_id=owner.id,
                     new_value={"sources": len(sources), "documents": len(documents),
                                "knowledge": len(knowledge), "jobs": len(jobs),
                                "conversations": len(conversations)})
    db.commit()
    return {
        "user": {"id": owner.id, "name": owner.name, "email": owner.email, "role": owner.role,
                 "status": owner.status, "organization_id": org_id},
        "sources": [{"id": s.id, "title": s.title, "source_type": s.source_type, "url": s.url,
                     "archived_at": s.archived_at, "archive_reason": s.archive_reason,
                     "created_at": s.created_at, "updated_at": s.updated_at} for s in sources],
        "documents": [{"id": d.id, "source_id": d.source_id, "title": d.title,
                       "mime_type": d.mime_type, "created_at": d.created_at} for d in documents],
        "knowledge": [{"id": k.id, "canonical_name": k.canonical_name, "object_type": k.object_type,
                       "status": k.status, "version": k.version, "updated_at": k.updated_at} for k in knowledge],
        "jobs": [{"id": j.id, "job_key": j.job_key, "goal": j.goal, "status": j.status,
                  "stop_reason": j.stop_reason, "created_at": j.created_at, "stage": j.stage} for j in jobs],
        "conversations": [{"id": chat.id, "title": chat.title, "state": chat.state,
                           "message_count": chat.message_count, "last_message_at": chat.last_message_at,
                           "knowledge_object_id": chat.knowledge_object_id}
                          for chat in conversations],
    }


@router.get("/users/{owner_id}/conversations/{conversation_id}")
def owner_conversation(owner_id: UUID, conversation_id: UUID, actor: User = PlatformAdmin,
                       db: Session = Depends(get_db)):
    from app.models.conversation import Conversation, ConversationMessage

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    chat = db.scalar(select(Conversation).where(Conversation.id == conversation_id,
        Conversation.organization_id == owner.organization_id, Conversation.user_id == owner.id))
    if chat is None:
        raise HTTPException(404, "Conversation not found")
    messages = db.scalars(select(ConversationMessage).where(
        ConversationMessage.organization_id == owner.organization_id,
        ConversationMessage.conversation_id == chat.id
    ).order_by(ConversationMessage.position).limit(1000)).all()
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.conversation.read", resource_type="conversation", resource_id=chat.id,
                     new_value={"owner_user_id": str(owner.id), "messages": len(messages)})
    db.commit()
    return {"id": chat.id, "title": chat.title, "state": chat.state,
            "messages": [{"id": m.id, "position": m.position, "role": m.role, "text": m.text,
                          "answer_state": m.answer_state, "created_at": m.created_at,
                          "input_tokens": m.input_tokens, "output_tokens": m.output_tokens,
                          "cost": m.cost, "cost_currency": m.cost_currency, "stop_reason": m.stop_reason,
                          "error": m.error} for m in messages]}


@router.post("/users/{owner_id}/sources")
def create_owner_source(owner_id: UUID, payload: dict, actor: User = PlatformAdmin,
                        db: Session = Depends(get_db)):
    from app.schemas.source import SourceCreate, SourceRead
    from app.services import source_service

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    data = SourceCreate.model_validate(payload)
    source = source_service.create_source(db, organization_id=owner.organization_id,
        actor_user_id=actor.id, owner_user_id=owner.id, **data.model_dump())
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.source.created", resource_type="source", resource_id=source.id,
                     new_value={"owner_user_id": str(owner.id), "title": source.title})
    db.commit()
    return SourceRead.model_validate(source)


@router.patch("/users/{owner_id}/sources/{source_id}")
def update_owner_source(owner_id: UUID, source_id: UUID, payload: dict, actor: User = PlatformAdmin,
                        db: Session = Depends(get_db)):
    from app.models.source import Source
    from app.schemas.source import SourceRead, SourceUpdate
    from app.services import source_service

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    source = db.scalar(select(Source).where(Source.id == source_id,
        Source.organization_id == owner.organization_id, Source.owner_user_id == owner.id))
    if source is None:
        raise HTTPException(404, "Source not found")
    data = SourceUpdate.model_validate(payload).model_dump(exclude_unset=True)
    source_service.update_source(db, source=source, actor_user_id=actor.id, **data)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.source.updated", resource_type="source", resource_id=source.id,
                     new_value={"owner_user_id": str(owner.id), "fields": sorted(data)})
    db.commit()
    return SourceRead.model_validate(source)


@router.post("/users/{owner_id}/sources/{source_id}/trash")
def trash_owner_source(owner_id: UUID, source_id: UUID, actor: User = PlatformAdmin,
                       db: Session = Depends(get_db)):
    from app.models.source import Source
    from app.services import source_service, source_trash_files

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    source = db.scalar(select(Source).where(Source.id == source_id,
        Source.organization_id == owner.organization_id, Source.owner_user_id == owner.id).with_for_update())
    if source is None:
        raise HTTPException(404, "Source not found")
    if source.archive_reason != "private_trash":
        source_trash_files.relocate(db, source)
        source_service.set_archived(db, source=source, actor_user_id=actor.id,
                                    archived=True, reason="private_trash")
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.source.trashed", resource_type="source", resource_id=source.id,
                     new_value={"owner_user_id": str(owner.id)})
    db.commit()
    return {"id": source.id, "archived_at": source.archived_at}


@router.post("/users/{owner_id}/sources/{source_id}/restore")
def restore_owner_source(owner_id: UUID, source_id: UUID, actor: User = PlatformAdmin,
                         db: Session = Depends(get_db)):
    from app.models.source import Source
    from app.services import source_service, source_trash_files

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    source = db.scalar(select(Source).where(Source.id == source_id,
        Source.organization_id == owner.organization_id, Source.owner_user_id == owner.id).with_for_update())
    if source is None or source.archived_at is None or source.archive_reason != "private_trash":
        raise HTTPException(404, "Trash source not found")
    source_trash_files.relocate(db, source, restoring=True)
    source_service.set_archived(db, source=source, actor_user_id=actor.id, archived=False)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.source.restored", resource_type="source", resource_id=source.id,
                     new_value={"owner_user_id": str(owner.id)})
    db.commit()
    return {"id": source.id, "restored": True}


@router.delete("/users/{owner_id}/sources/{source_id}/trash", status_code=204)
def purge_owner_source(owner_id: UUID, source_id: UUID, actor: User = PlatformAdmin,
                       db: Session = Depends(get_db)) -> Response:
    from app.models.source import Source
    from app.services import source_service, source_trash_files

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    source = db.scalar(select(Source).where(Source.id == source_id,
        Source.organization_id == owner.organization_id, Source.owner_user_id == owner.id).with_for_update())
    if source is None or source.archived_at is None or source.archive_reason != "private_trash":
        raise HTTPException(404, "Trash source not found")
    trash_paths = source_trash_files.purge_paths(db, source)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.source.purged", resource_type="source", resource_id=source_id,
                     new_value={"owner_user_id": str(owner.id)})
    source_service.delete_source(db, source=source, actor_user_id=actor.id)
    for path in trash_paths:
        path.unlink(missing_ok=True)
    return Response(status_code=204)



@router.post("/users/{owner_id}/knowledge", status_code=201)
def create_owner_knowledge(owner_id: UUID, payload: dict, actor: User = PlatformAdmin,
                           db: Session = Depends(get_db)):
    from app.schemas.knowledge_object import KnowledgeObjectCreate, KnowledgeObjectRead
    from app.services import knowledge_service

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    data = KnowledgeObjectCreate.model_validate(payload)
    try:
        item = knowledge_service.create_knowledge_object(
            db, organization_id=owner.organization_id, canonical_name=data.canonical_name,
            slug=data.slug, object_type=data.object_type, description=data.description,
            language=data.language, confidence=data.confidence, actor_user_id=actor.id,
            owner_user_id=owner.id,
        )
    except knowledge_service.SlugConflictError as exc:
        raise HTTPException(409, f"Could not allocate a unique knowledge slug: {exc}") from None
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.knowledge.created", resource_type="knowledge_object", resource_id=item.id,
                     new_value={"owner_user_id": str(owner.id), "canonical_name": item.canonical_name})
    db.commit()
    return KnowledgeObjectRead.model_validate(item)


@router.get("/users/{owner_id}/knowledge/{knowledge_id}/details")
def read_owner_knowledge_details(owner_id: UUID, knowledge_id: UUID,
                                 actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    from app.services import knowledge_service, provenance_service

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    item = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=owner.organization_id, user_id=owner.id)
    provenance = provenance_service.get_knowledge_provenance(
        db, ko_id=item.id, org_id=owner.organization_id, user_id=owner.id, limit=500, offset=0)
    versions = knowledge_service.list_knowledge_versions(
        db, knowledge_object_id=item.id, organization_id=owner.organization_id, user_id=owner.id)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.knowledge_details.read", resource_type="knowledge_object",
                     resource_id=item.id, new_value={"owner_user_id": str(owner.id),
                                                     "claims": provenance.get("total_claims", 0)})
    db.commit()
    return {
        "knowledge": {"id": item.id, "canonical_name": item.canonical_name, "slug": item.slug,
                      "object_type": item.object_type, "description": item.description,
                      "status": item.status, "language": item.language, "confidence": item.confidence,
                      "version": item.version, "created_at": item.created_at, "updated_at": item.updated_at,
                      "public_visibility": item.public_visibility, "ai_visibility": item.ai_visibility},
        "provenance": provenance,
        "versions": [{"version": v.version, "snapshot": v.snapshot, "change_summary": v.change_summary,
                      "created_by": v.created_by, "created_at": v.created_at} for v in versions],
    }


@router.patch("/users/{owner_id}/knowledge/{knowledge_id}")
def update_owner_knowledge(owner_id: UUID, knowledge_id: UUID, payload: dict,
                           actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    from app.models.knowledge_object import KnowledgeObject
    from app.schemas.knowledge_object import KnowledgeObjectUpdate
    from app.services import knowledge_service

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    item = db.scalar(select(KnowledgeObject).where(KnowledgeObject.id == knowledge_id,
        KnowledgeObject.organization_id == owner.organization_id, KnowledgeObject.owner_user_id == owner.id))
    if item is None:
        raise HTTPException(404, "Knowledge object not found")
    data = KnowledgeObjectUpdate.model_validate(payload).model_dump(exclude_unset=True)
    knowledge_service.update_knowledge_object(db, obj=item,
        canonical_name=data.get("canonical_name"), description=data.get("description"),
        status=data.get("status"), language=data.get("language"), confidence=data.get("confidence"),
        public_visibility=data.get("public_visibility"), ai_visibility=data.get("ai_visibility"),
        change_summary=data.get("change_summary"), category_id=data.get("category_id"), actor_user_id=actor.id)
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.knowledge.updated", resource_type="knowledge_object", resource_id=item.id,
                     new_value={"owner_user_id": str(owner.id), "fields": sorted(data)})
    db.commit()
    return {"id": item.id, "canonical_name": item.canonical_name, "status": item.status, "version": item.version}


@router.post("/users/{owner_id}/jobs/{job_key}/control")
def control_owner_job(owner_id: UUID, job_key: str, payload: dict,
                      actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    from app.models.ai_center import AIJob
    from app.services import ai_job_service

    owner = db.get(User, owner_id)
    if owner is None:
        raise HTTPException(404, "User not found")
    job = db.scalar(select(AIJob).where(AIJob.organization_id == owner.organization_id,
        AIJob.created_by_user_id == owner.id, AIJob.job_key == job_key,
        AIJob.chat_deleted_at.is_(None)).with_for_update())
    if job is None:
        raise HTTPException(404, "Job not found")
    action = payload.get("action")
    if action not in ("resume", "pause", "cancel", "switch"):
        raise HTTPException(422, "Action must be resume, pause, cancel, or switch")
    if action == "resume":
        if job.status not in ("paused", "blocked"):
            raise HTTPException(409, f"Job is {job.status}; only paused or blocked jobs can resume")
        job.status, job.resume_after, job.auto_resume_count = "queued", None, 0
        db.commit()
        from app.workers.tasks import run_ai_job
        run_ai_job.delay(str(job.id))
    else:
        try:
            account_id = payload.get("account_id")
            if action == "switch":
                if not account_id:
                    raise HTTPException(422, "account_id is required when switching")
                try:
                    account_id = UUID(str(account_id))
                except (TypeError, ValueError):
                    raise HTTPException(422, "account_id must be a UUID") from None
            ai_job_service.request_control(db, job, action, account_id=account_id, actor_user_id=actor.id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    record_audit_log(db, organization_id=owner.organization_id, user_id=actor.id,
                     action="admin.job.control", resource_type="ai_job", resource_id=job.id,
                     new_value={"owner_user_id": str(owner.id), "action": action})
    db.commit()
    return {"job_key": job.job_key, "status": job.status, "stop_reason": job.stop_reason}


def _billing_rows():
    """Aggregate each ledger/reservation once before joining to a wallet."""
    ledger = (select(
        WalletLedgerEntry.wallet_id.label("wallet_id"),
        func.sum(WalletLedgerEntry.amount_cents).label("available"),
        func.sum(WalletLedgerEntry.amount_cents).filter(
            WalletLedgerEntry.entry_type == "ai_usage_charge").label("ai_charges"),
    ).group_by(WalletLedgerEntry.wallet_id).subquery())
    holds = (select(
        WalletReservation.wallet_id.label("wallet_id"),
        func.sum(WalletReservation.amount_cents).label("reserved"),
    ).where(WalletReservation.status == "held")
        .group_by(WalletReservation.wallet_id).subquery())
    payments = (select(
        Payment.wallet_id.label("wallet_id"),
        func.count(Payment.id).filter(Payment.status == "pending").label("pending"),
    ).group_by(Payment.wallet_id).subquery())
    return (select(
        Wallet.organization_id.label("organization_id"),
        Organization.name.label("organization_name"),
        Wallet.currency.label("currency"),
        func.coalesce(ledger.c.available, 0).label("available_cents"),
        func.coalesce(holds.c.reserved, 0).label("reserved_cents"),
        (-func.coalesce(ledger.c.ai_charges, 0)).label("consumed_cents"),
        func.coalesce(payments.c.pending, 0).label("pending_payments"),
    ).join(Organization, Organization.id == Wallet.organization_id)
        .outerjoin(ledger, ledger.c.wallet_id == Wallet.id)
        .outerjoin(holds, holds.c.wallet_id == Wallet.id)
        .outerjoin(payments, payments.c.wallet_id == Wallet.id))


@router.get("/billing")
def platform_billing(q: str = Query("", max_length=200), limit: int = Query(20, ge=1, le=100),
                     offset: int = Query(0, ge=0), actor: User = PlatformAdmin,
                     db: Session = Depends(get_db)):
    """Cross-tenant read model. Amounts in different currencies are never added together.

    An organization without a wallet has no balance; this read does not create one.
    No credential, provider charge, private ledger note or per-user usage is exposed.
    """
    from app.services.billing_service import provider_status

    rows = _billing_rows().subquery()
    totals = db.execute(select(
        rows.c.currency, func.count().label("wallet_count"),
        func.sum(rows.c.available_cents).label("available_cents"),
        func.sum(rows.c.reserved_cents).label("reserved_cents"),
        func.sum(rows.c.consumed_cents).label("consumed_cents"),
    ).group_by(rows.c.currency)).mappings().all()
    stmt = select(rows)
    if q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(rows.c.organization_name.ilike(term),
                              rows.c.organization_id.cast(String).ilike(term)))
    count = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    page = db.execute(stmt.order_by(rows.c.organization_name, rows.c.organization_id)
                      .limit(limit).offset(offset)).mappings().all()
    record_audit_log(db, organization_id=actor.organization_id, user_id=actor.id,
                     action="admin.billing.list_read", resource_type="platform_billing", resource_id=None,
                     new_value={"q": q.strip(), "offset": offset, "limit": limit})
    db.commit()
    return {
        "as_of": datetime.now(timezone.utc), "total": count, "limit": limit, "offset": offset,
        "wallet_count": sum(int(row["wallet_count"]) for row in totals),
        "currency_totals": [
            {key: (int(row[key]) if key != "currency" else row[key])
             for key in ("currency", "wallet_count", "available_cents", "reserved_cents", "consumed_cents")}
            for row in totals],
        "items": [
            {**dict(row), "available_cents": int(row["available_cents"]),
             "reserved_cents": int(row["reserved_cents"]),
             "consumed_cents": int(row["consumed_cents"]),
             "pending_payments": int(row["pending_payments"])}
            for row in page],
        "payment_provider": provider_status(),
    }


@router.get("/billing/{organization_id}/ledger")
def platform_billing_ledger(organization_id: UUID, p: PaginationParams = Depends(),
                            actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    """A bounded, audited cross-tenant ledger view. Sensitive notes stay server-side."""
    org = db.get(Organization, organization_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    stmt = select(WalletLedgerEntry).where(WalletLedgerEntry.organization_id == organization_id)
    count = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    records = db.scalars(stmt.order_by(WalletLedgerEntry.created_at.desc(),
                                       WalletLedgerEntry.id.desc()).limit(p.limit).offset(p.offset)).all()
    record_audit_log(db, organization_id=organization_id, user_id=actor.id,
                     action="admin.billing.ledger_read", resource_type="organization",
                     resource_id=organization_id, new_value={"offset": p.offset, "limit": p.limit})
    db.commit()
    return {"total": count, "limit": p.limit, "offset": p.offset,
            "items": [{"id": row.id, "entry_type": row.entry_type, "amount_cents": row.amount_cents,
                       "reference": row.reference, "payment_id": row.payment_id,
                       "created_at": row.created_at} for row in records]}


class AdminAdjustmentIn(BaseModel):
    amount_cents: int = Field(ge=-10_000_000, le=10_000_000)
    currency: str = Field(min_length=3, max_length=3, pattern="^[A-Z]{3}$")
    reason: str = Field(min_length=10, max_length=200)
    idempotency_key: str = Field(min_length=8, max_length=200)

    @model_validator(mode="after")
    def nonzero(self) -> "AdminAdjustmentIn":
        if self.amount_cents == 0 or not self.reason.strip():
            raise ValueError("A nonzero adjustment and a reason are required.")
        return self


@router.post("/billing/{organization_id}/adjustments")
def platform_adjust_credit(organization_id: UUID, body: AdminAdjustmentIn,
                           actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    """Grant or remove platform credit, never represent a provider refund.

    The wallet row lock serializes this operation with reservations. The ledger row
    and the audit record commit together. A retried request returns the first result.
    """
    from app.services import billing_service

    org = db.get(Organization, organization_id)
    if org is None:
        raise HTTPException(404, "Organization not found")
    wallet = billing_service.wallet(db, organization_id, lock=True)
    if wallet.currency != body.currency:
        raise HTTPException(409, "Currency does not match the organization's wallet.")
    existing = db.scalar(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == organization_id,
        WalletLedgerEntry.idempotency_key == body.idempotency_key))
    expected_type = "credit_granted" if body.amount_cents > 0 else "manual_adjustment"
    if existing is not None:
        if (existing.entry_type != expected_type or existing.amount_cents != body.amount_cents
                or existing.reference != body.reason.strip()):
            raise HTTPException(409, "Idempotency key belongs to a different adjustment.")
        result = {**billing_service.balances(db, wallet), "entry_id": existing.id,
                  "idempotent_replay": True}
        db.commit()
        return result
    if body.amount_cents < 0 and billing_service.balances(db, wallet)["available_cents"] < -body.amount_cents:
        raise HTTPException(409, "Manual debit exceeds available credit.")
    entry = WalletLedgerEntry(
        organization_id=organization_id, wallet_id=wallet.id, entry_type=expected_type,
        amount_cents=body.amount_cents, idempotency_key=body.idempotency_key,
        reference=body.reason.strip(),
    )
    db.add(entry)
    db.flush()
    record_audit_log(db, organization_id=organization_id, user_id=actor.id,
                     action="admin.billing.credit_adjusted", resource_type="wallet_ledger",
                     resource_id=entry.id,
                     new_value={"amount_cents": body.amount_cents, "currency": wallet.currency,
                                "reason": body.reason.strip(), "organization_id": str(organization_id)})
    result = {**billing_service.balances(db, wallet), "entry_id": entry.id, "idempotent_replay": False}
    db.commit()
    return result


@router.get("/users/{user_id}/activity")
def platform_user_activity(user_id: UUID, p: PaginationParams = Depends(),
                           actor: User = PlatformAdmin, db: Session = Depends(get_db)):
    """Bounded audit and sign-in session history for one identified user."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    events = select(AuditLog).where(AuditLog.user_id == user_id,
                                    AuditLog.organization_id == user.organization_id)
    sessions = select(AuthSession).where(AuthSession.user_id == user_id,
                                         AuthSession.organization_id == user.organization_id)
    event_count = db.scalar(select(func.count()).select_from(events.subquery())) or 0
    session_count = db.scalar(select(func.count()).select_from(sessions.subquery())) or 0
    event_rows = db.scalars(events.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                            .limit(p.limit).offset(p.offset)).all()
    session_rows = db.scalars(sessions.order_by(AuthSession.created_at.desc(), AuthSession.id.desc())
                              .limit(p.limit).offset(p.offset)).all()
    record_audit_log(db, organization_id=user.organization_id, user_id=actor.id,
                     action="admin.user.activity_read", resource_type="user", resource_id=user.id,
                     new_value={"offset": p.offset, "limit": p.limit})
    db.commit()
    return {"limit": p.limit, "offset": p.offset,
            "events_total": event_count, "sessions_total": session_count,
            "events": [{"id": row.id, "action": row.action, "resource_type": row.resource_type,
                        "created_at": row.created_at} for row in event_rows],
            "sessions": [{"id": row.id, "kind": row.session_kind, "started_at": row.created_at,
                          "last_used_at": row.last_used_at, "expires_at": row.expires_at,
                          "revoked_at": row.revoked_at, "revoked_reason": row.revoked_reason}
                         for row in session_rows]}


@router.post("/users/{user_id}/force-signout")
def platform_force_signout(user_id: UUID, actor: User = PlatformAdmin,
                           db: Session = Depends(get_db)):
    """Immediately invalidate access JWTs and all browser/native refresh sessions."""
    if user_id == actor.id:
        raise HTTPException(409, "A platform administrator cannot force-sign-out themselves.")
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        raise HTTPException(404, "User not found")
    now = datetime.now(timezone.utc)
    target.token_generation += 1
    result = db.execute(update(AuthSession).where(
        AuthSession.user_id == user_id, AuthSession.organization_id == target.organization_id,
        AuthSession.revoked_at.is_(None)).values(
            revoked_at=now, revoked_reason="admin_forced",
            previous_token_hash=None, previous_until=None))
    record_audit_log(db, organization_id=target.organization_id, user_id=actor.id,
                     action="admin.user.force_signout", resource_type="user", resource_id=target.id,
                     new_value={"sessions_revoked": result.rowcount, "token_generation": target.token_generation})
    db.commit()
    return {"sessions_revoked": result.rowcount}


@router.post("/users/{user_id}/password-reset", status_code=202)
def platform_request_password_reset(user_id: UUID, actor: User = PlatformAdmin,
                                    db: Session = Depends(get_db)) -> dict:
    """Send a one-use recovery link to the user's registered email; never expose it to the administrator."""
    from app.services import password_reset_service

    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found")
    outcome = password_reset_service.issue(db, target, admin=actor)
    if outcome == "unavailable":
        raise HTTPException(503, "Recovery email is not configured or could not be sent")
    if outcome == "rate_limited":
        raise HTTPException(429, "Recovery emails for this account are temporarily limited")
    if outcome == "inactive":
        raise HTTPException(409, "Restore and activate the account before recovery")
    return {"status": "sent", "email": target.email}

