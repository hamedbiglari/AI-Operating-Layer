"""
Platform admin API: cross-organization operations are restricted to users with a platform_admins grant.

Every route depends on `require_platform_admin`, checked against the database on each request. Support
operations scope resource queries by both organization and owner, and audit privileged reads and changes
without copying customer content into the audit log.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import PlainTextResponse
from app.core.config import settings
from pydantic import BaseModel, EmailStr, Field, model_validator
from sqlalchemy import String, cast, case, func, or_, select, update
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.ai_center import AIJob
from app.models.auth_session import AuthSession
from app.models.ai_execution import AIExecution
from app.models.audit_log import ArchivedAuditLog, AuditLog
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.knowledge_object import KnowledgeObject
from app.models.publication_integrity import RETRACTED_STATUS_VALUES
from app.models.source import Source
from app.models.billing_wallet import SETTLEMENT_RELEASE_NOTE, Wallet, WalletLedgerEntry, WalletReservation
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
from app.ingestion.storage import get_store
from app.schemas.source import SourceArchive, SourceCreate, SourceRead, SourceUpdate
from app.schemas.knowledge_gap import KnowledgeGapUpdate
from app.schemas.knowledge_object import KnowledgeObjectCreate, KnowledgeObjectRead, KnowledgeObjectUpdate
from app.services import ingestion_job_service, ingestion_service, source_service
from app.services.audit import record_audit_log
from app.workers.tasks import ingest_document_job

class SupportConflictReviewIn(BaseModel):
    status: Literal["unreviewed", "under_review", "partially_resolved", "resolved", "unresolvable"]
    note: str | None = Field(default=None, max_length=4000)

    model_config = {"extra": "forbid"}


router = APIRouter(prefix="/admin", tags=["platform-admin"])
PlatformAdmin = Depends(require_platform_admin)
logger = logging.getLogger(__name__)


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
    # Sources whose findings are excluded because the publication is retracted (master prompt 20.7/20.8).
    retracted_sources_excluded: int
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
        retracted_sources_excluded=_count(db, select(Source.id).where(
            Source.publication_integrity_status.in_(RETRACTED_STATUS_VALUES))),
        as_of=now,
    )


@router.get("/billing/wallets")
def list_platform_wallets(
    p: PaginationParams = Depends(),
    q: str | None = Query(default=None, max_length=200),
    actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """List each user's wallet plus frozen, unallocated pre-migration balances."""
    ledger = (
        select(
            WalletLedgerEntry.wallet_id.label("wallet_id"),
            func.sum(WalletLedgerEntry.amount_cents).label("available_cents"),
            func.sum(case(
                (WalletLedgerEntry.entry_type == "ai_usage_charge", WalletLedgerEntry.amount_cents),
                else_=0,
            )).label("usage_charge_cents"),
        ).group_by(WalletLedgerEntry.wallet_id).subquery()
    )
    held = (
        select(
            WalletReservation.wallet_id.label("wallet_id"),
            func.sum(WalletReservation.amount_cents).label("reserved_cents"),
        ).where(WalletReservation.status == "held").group_by(WalletReservation.wallet_id).subquery()
    )
    stmt = (
        select(
            User.id, User.name, User.email, User.status,
            Organization.id, Organization.name, Organization.slug, Organization.status,
            Wallet.id, func.coalesce(Wallet.currency, settings.WALLET_CURRENCY).label("currency"),
            func.coalesce(ledger.c.available_cents, 0).label("available_cents"),
            func.coalesce(held.c.reserved_cents, 0).label("reserved_cents"),
            func.coalesce(ledger.c.usage_charge_cents, 0).label("usage_charge_cents"),
        )
        .join(Organization, Organization.id == User.organization_id)
        .outerjoin(Wallet, (Wallet.owner_user_id == User.id) & (Wallet.organization_id == User.organization_id))
        .outerjoin(ledger, ledger.c.wallet_id == Wallet.id)
        .outerjoin(held, held.c.wallet_id == Wallet.id)
    )
    legacy_stmt = (
        select(
            Wallet.id, Wallet.organization_id, Organization.name, Organization.slug,
            Organization.status, Wallet.currency,
            func.coalesce(ledger.c.available_cents, 0).label("available_cents"),
            func.coalesce(held.c.reserved_cents, 0).label("reserved_cents"),
            func.coalesce(ledger.c.usage_charge_cents, 0).label("usage_charge_cents"),
        )
        .join(Organization, Organization.id == Wallet.organization_id)
        .outerjoin(ledger, ledger.c.wallet_id == Wallet.id)
        .outerjoin(held, held.c.wallet_id == Wallet.id)
        .where(Wallet.owner_user_id.is_(None))
    )
    query = (q or "").strip()
    if query:
        like = "%" + query + "%"
        stmt = stmt.where(or_(
            User.name.ilike(like), User.email.ilike(like), cast(User.id, String).ilike(like),
            Organization.name.ilike(like), Organization.slug.ilike(like),
            cast(Organization.id, String).ilike(like),
        ))
        legacy_stmt = legacy_stmt.where(or_(
            Organization.name.ilike(like), Organization.slug.ilike(like),
            cast(Organization.id, String).ilike(like), cast(Wallet.id, String).ilike(like),
        ))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(Organization.name.asc(), User.name.asc(), User.id.asc())
        .limit(p.limit).offset(p.offset)
    ).all()
    items = []
    for (user_id, user_name, email, user_status, org_id, org_name, slug, org_status,
         wallet_id, currency, available, reserved, usage_charge) in rows:
        available_cents, reserved_cents = int(available or 0), int(reserved or 0)
        items.append({
            "wallet_id": str(wallet_id) if wallet_id else None,
            "user_id": str(user_id), "user_name": user_name, "email": email,
            "user_status": user_status.value if hasattr(user_status, "value") else str(user_status),
            "organization_id": str(org_id), "organization_name": org_name, "slug": slug,
            "organization_status": org_status.value if hasattr(org_status, "value") else str(org_status),
            "currency": currency, "available_cents": available_cents, "reserved_cents": reserved_cents,
            "consumed_cents": -int(usage_charge or 0), "balance_cents": available_cents + reserved_cents,
        })
    legacy_total = db.scalar(select(func.count()).select_from(legacy_stmt.subquery())) or 0
    legacy_rows = db.execute(
        legacy_stmt.order_by(Organization.name.asc(), Wallet.id.asc()).limit(p.limit).offset(p.offset)
    ).all()
    legacy_wallets = []
    for wallet_id, org_id, org_name, slug, org_status, currency, available, reserved, usage_charge in legacy_rows:
        available_cents, reserved_cents = int(available or 0), int(reserved or 0)
        legacy_wallets.append({
            "wallet_id": str(wallet_id), "user_id": None, "user_name": None, "email": None,
            "organization_id": str(org_id), "organization_name": org_name, "slug": slug,
            "organization_status": org_status.value if hasattr(org_status, "value") else str(org_status),
            "currency": currency, "available_cents": available_cents, "reserved_cents": reserved_cents,
            "consumed_cents": -int(usage_charge or 0), "balance_cents": available_cents + reserved_cents,
            "requires_allocation": True,
        })
    as_of = datetime.now(timezone.utc)
    record_audit_log(
        db, organization_id=actor.organization_id, user_id=actor.id,
        action="platform_billing.wallet_directory_read", resource_type="platform_billing",
        resource_id=None,
        new_value={"total_users": total, "returned_users": len(items),
                   "legacy_wallets": legacy_total, "filtered": bool(query)},
    )
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset,
            "legacy_wallets": legacy_wallets, "legacy_total": legacy_total, "as_of": as_of}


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
    # Only platform-admin routes call this mapper; the dependency above them
    # enforces the cross-organization boundary.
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
               actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> Page[AdminUser]:
    """Deleted users (V5-admin-trash) are left out unless include_deleted=true; deleted_only=true is the trash."""
    stmt = _users_stmt()
    if deleted_only:
        stmt = stmt.where(User.deleted_at.is_not(None))
    elif not include_deleted:
        stmt = stmt.where(User.deleted_at.is_(None))
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.name.ilike(like), User.email.ilike(like),
                              Organization.name.ilike(like),
                              cast(User.id, String).ilike(like)))
    if status is not None:
        stmt = stmt.where(User.status == status)
    total = _count(db, stmt)
    stmt = apply_sort(stmt, User, sort, default_field="created_at")
    rows = db.execute(stmt.limit(p.limit).offset(p.offset)).all()
    items = [_admin_user(u, n, g, support_id is not None) for u, n, g, support_id in rows]
    record_audit_log(
        db, organization_id=actor.organization_id, user_id=actor.id,
        action="support_access.user_directory_read", resource_type="support_access",
        resource_id=None,
        new_value={"scope": "user_directory", "returned_user_ids": [str(u.id) for u, *_ in rows],
                   "query_present": bool(q and q.strip()), "count": len(items)},
    )
    db.commit()
    return Page[AdminUser](items=items, total=total, limit=p.limit, offset=p.offset)


@router.get("/users/{user_id}", response_model=AdminUser)
def get_user(user_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db)) -> AdminUser:
    row = db.execute(_users_stmt().where(User.id == user_id)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found.")
    _support_access_audit(db, actor=actor, target=row[0], scope="profile_read",
                          target_resource_type="user", target_resource_id=row[0].id)
    db.commit()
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
    # Keep any unspent balance in an unallocated wallet before deleting its owner.
    db.execute(update(Wallet).where(Wallet.owner_user_id == target.id).values(owner_user_id=None))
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
    from app.services.support_attachment_storage import get_support_attachment_store
    try:
        get_support_attachment_store().delete_owner(org, user_id)
    except OSError:
        logger.exception("Could not remove private support files after permanent user purge.")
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


def _support_target_user(db: Session, user_id: UUID) -> User:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return target


def _support_access_audit(
    db: Session, *, actor: User, target: User, scope: str,
    target_resource_type: str | None = None, target_resource_id: UUID | None = None,
    details: dict | None = None,
) -> None:
    """Record privileged support access without placing customer content in the audit log."""
    value = {"subject_user_id": str(target.id), "scope": scope}
    if target_resource_type:
        value["target_resource_type"] = target_resource_type
    if target_resource_id:
        value["target_resource_id"] = str(target_resource_id)
    if details:
        value.update(details)
    record_audit_log(
        db, organization_id=target.organization_id, user_id=actor.id,
        action=f"support_access.{scope}", resource_type="support_access",
        resource_id=target.id, new_value=value,
    )


def _support_source(db: Session, *, target: User, source_id: UUID) -> Source:
    return source_service.get_source_or_404(
        db, source_id=source_id, organization_id=target.organization_id, user_id=target.id,
    )


@router.get("/support/users/{user_id}/profile")
def get_support_profile(user_id: UUID, actor: User = PlatformAdmin,
                        db: Session = Depends(get_db)) -> dict:
    """A platform administrator can view the target account; every access is attributed."""
    target = _support_target_user(db, user_id)
    organization_name = db.scalar(select(Organization.name).where(Organization.id == target.organization_id))
    _support_access_audit(db, actor=actor, target=target, scope="profile_read",
                          target_resource_type="user", target_resource_id=target.id)
    db.commit()
    return {
        "user_id": str(target.id), "email": target.email, "name": target.name,
        "role": target.role.value, "status": target.status.value,
        "organization_id": str(target.organization_id), "organization_name": organization_name,
        "support_access_mode": "platform_admin", "support_access_expires_at": None,
    }


@router.get("/support/users/{user_id}/structure")
def get_support_structure(user_id: UUID, actor: User = PlatformAdmin,
                          db: Session = Depends(get_db)) -> dict:
    """Return owner-scoped library counts; the platform-admin access is audited."""
    target = _support_target_user(db, user_id)
    from app.models.claim import Claim
    from app.models.evidence import Evidence

    org_id = target.organization_id
    owned_knowledge = select(KnowledgeObject.id).where(
        KnowledgeObject.organization_id == org_id, KnowledgeObject.owner_user_id == target.id,
    )
    owned_sources = select(Source.id).where(
        Source.organization_id == org_id, Source.owner_user_id == target.id,
    )
    counts = {
        "knowledge_objects": db.scalar(select(func.count()).select_from(KnowledgeObject).where(
            KnowledgeObject.organization_id == org_id, KnowledgeObject.owner_user_id == target.id,
        )) or 0,
        "sources": db.scalar(select(func.count()).select_from(Source).where(
            Source.organization_id == org_id, Source.owner_user_id == target.id,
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
        KnowledgeObject.organization_id == org_id, KnowledgeObject.owner_user_id == target.id,
    ).group_by(KnowledgeObject.status)).all())
    source_status = dict(db.execute(select(Source.archived_at.is_not(None), func.count()).where(
        Source.organization_id == org_id, Source.owner_user_id == target.id,
    ).group_by(Source.archived_at.is_not(None))).all())
    _support_access_audit(db, actor=actor, target=target, scope="structure_read")
    db.commit()
    return {
        "user_id": str(target.id), "counts": counts,
        "knowledge_objects_by_status": {str(key.value): value for key, value in knowledge_status.items()},
        "sources_archived": int(source_status.get(True, 0)),
        "sources_active": int(source_status.get(False, 0)),
        "support_access_mode": "platform_admin", "content_returned": False,
    }


@router.get("/support/users/{user_id}/sources")
def get_support_sources(
    user_id: UUID, p: PaginationParams = Depends(),
    include_archived: bool = Query(default=True), actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """List sources for one target user, always constrained by organization and owner."""
    target = _support_target_user(db, user_id)
    stmt = select(Source).where(Source.organization_id == target.organization_id,
                                Source.owner_user_id == target.id)
    if not include_archived:
        stmt = stmt.where(Source.archived_at.is_(None))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    sources = db.scalars(stmt.order_by(Source.updated_at.desc(), Source.id)
                          .limit(p.limit).offset(p.offset)).all()
    _support_access_audit(db, actor=actor, target=target, scope="sources_list",
                          details={"count": len(sources), "include_archived": include_archived})
    db.commit()
    return {"items": [SourceRead.model_validate(s).model_dump(mode="json", by_alias=True) for s in sources],
            "total": total, "limit": p.limit, "offset": p.offset}


@router.post("/support/users/{user_id}/sources", response_model=SourceRead, status_code=201)
def create_support_source(
    user_id: UUID, payload: SourceCreate, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> Source:
    """Create a source owned by the selected user while retaining the admin as the audit actor."""
    target = _support_target_user(db, user_id)
    values = payload.model_dump()
    source = source_service.create_source(
        db, organization_id=target.organization_id, **values,
        actor_user_id=actor.id, owner_user_id=target.id, commit=False, registration_method="administrator_assisted",
    )
    _support_access_audit(db, actor=actor, target=target, scope="source_created",
                          target_resource_type="source", target_resource_id=source.id)
    db.commit()
    db.refresh(source)
    return source


@router.patch("/support/users/{user_id}/sources/{source_id}", response_model=SourceRead)
def update_support_source(
    user_id: UUID, source_id: UUID, payload: SourceUpdate,
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> Source:
    """Edit a selected user's source; the platform administrator remains the audit actor."""
    target = _support_target_user(db, user_id)
    source = _support_source(db, target=target, source_id=source_id)
    updated = source_service.update_source(
        db, source=source, actor_user_id=actor.id, **payload.model_dump(exclude_unset=True),
    )
    _support_access_audit(db, actor=actor, target=target, scope="source_updated",
                          target_resource_type="source", target_resource_id=source.id)
    db.commit()
    return updated


@router.post("/support/users/{user_id}/sources/{source_id}/archive")
def archive_support_source(
    user_id: UUID, source_id: UUID, payload: SourceArchive,
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    target = _support_target_user(db, user_id)
    source = _support_source(db, target=target, source_id=source_id)
    _support_access_audit(db, actor=actor, target=target, scope="source_archived",
                          target_resource_type="source", target_resource_id=source.id)
    source_service.set_archived(db, source=source, actor_user_id=actor.id,
                                archived=True, reason=payload.reason)
    return {"id": str(source.id), "archived_at": source.archived_at}


@router.delete("/support/users/{user_id}/sources/{source_id}/archive")
def unarchive_support_source(
    user_id: UUID, source_id: UUID, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    target = _support_target_user(db, user_id)
    source = _support_source(db, target=target, source_id=source_id)
    _support_access_audit(db, actor=actor, target=target, scope="source_unarchived",
                          target_resource_type="source", target_resource_id=source.id)
    source_service.set_archived(db, source=source, actor_user_id=actor.id, archived=False)
    return {"id": str(source.id), "archived_at": None}


@router.delete("/support/users/{user_id}/sources/{source_id}", status_code=204)
def delete_support_source(
    user_id: UUID, source_id: UUID, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> Response:
    target = _support_target_user(db, user_id)
    source = _support_source(db, target=target, source_id=source_id)
    _support_access_audit(db, actor=actor, target=target, scope="source_deleted",
                          target_resource_type="source", target_resource_id=source.id)
    source_service.delete_source(db, source=source, actor_user_id=actor.id)
    return Response(status_code=204)


@router.post("/support/users/{user_id}/sources/{source_id}/upload", status_code=202)
async def upload_support_document(
    user_id: UUID, source_id: UUID, file: UploadFile = File(...),
    title: str | None = Form(default=None), language: str = Form(default="en"),
    ocr_languages: str = Form(default="eng"), enable_ocr: bool = Form(default=True),
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """Persist an original and queue the canonical ingestion worker for the selected user's source."""
    target = _support_target_user(db, user_id)
    source = _support_source(db, target=target, source_id=source_id)
    try:
        from app.ingestion.providers.ocr import safe_languages
        try:
            languages = safe_languages(ocr_languages)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        data = await file.read(ingestion_service.MAX_UPLOAD_BYTES + 1)
        filename = file.filename or "upload"
    finally:
        await file.close()

    document, conversion = ingestion_service.persist_source_only(
        db, organization_id=target.organization_id, actor_user_id=actor.id,
        source_id=source.id, filename=filename, data=data, title=title, language=language,
    )
    _support_access_audit(db, actor=actor, target=target, scope="document_uploaded",
                          target_resource_type="document", target_resource_id=document.id,
                          details={"source_id": str(source.id)})
    job, created = ingestion_job_service.create_ingestion_job(
        db, organization_id=target.organization_id, site_id=None,
        source_id=source.id, document_id=document.id, conversion_id=conversion.id,
        source_hash=conversion.source_hash, actor_user_id=actor.id,
        owner_user_id=target.id,
        idempotency_key=f"support-ingest:{target.id}:{source.id}:{document.id}",
        ocr_languages=languages, enable_ocr=enable_ocr, is_initial=True,
    )
    db.commit()
    db.refresh(job)
    if created:
        try:
            ingest_document_job.delay(str(job.id))
        except Exception as exc:  # the durable queued job is recovered by the existing sweeper
            logger.warning("support document ingestion enqueue failed for job %s: %s", job.id, exc)
    return {
        "job_id": str(job.id), "status": getattr(job.status, "value", job.status),
        "job_type": getattr(job.job_type, "value", job.job_type), "job_created": created,
        "source_hash": conversion.source_hash, "storage_path_recorded": bool(conversion.storage_path),
        "created_at": job.created_at, "status_url": f"/api/v1/documents/ingestion-jobs/{job.id}",
        "document_id": str(document.id), "conversion_id": str(conversion.id),
    }


@router.get("/support/users/{user_id}/sources/{source_id}/documents")
def get_support_documents(
    user_id: UUID, source_id: UUID, p: PaginationParams = Depends(),
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    target = _support_target_user(db, user_id)
    source = _support_source(db, target=target, source_id=source_id)
    stmt = (select(Document, DocumentConversion)
            .outerjoin(DocumentConversion, (DocumentConversion.document_id == Document.id)
                       & (DocumentConversion.organization_id == Document.organization_id)
                       & DocumentConversion.is_current.is_(True))
            .where(Document.organization_id == target.organization_id, Document.source_id == source.id))
    total = db.scalar(select(func.count()).select_from(Document).where(
        Document.organization_id == target.organization_id, Document.source_id == source.id,
    )) or 0
    rows = db.execute(stmt.order_by(Document.created_at.desc(), Document.id)
                      .limit(p.limit).offset(p.offset)).all()
    items = []
    for doc, conversion in rows:
        items.append({
            "id": str(doc.id), "source_id": str(source.id), "title": doc.title,
            "language": doc.language, "extraction_status": getattr(doc.extraction_status, "value", doc.extraction_status),
            "created_at": doc.created_at, "updated_at": doc.updated_at, "file_size": doc.file_size,
            "has_markdown": bool(doc.content),
            "has_original": bool(conversion and conversion.storage_path),
            "original_filename": conversion.original_filename if conversion else None,
            "conversion_status": getattr(conversion.conversion_status, "value", conversion.conversion_status)
                if conversion else None,
            "processing_state": conversion.processing_state if conversion else None,
        })
    _support_access_audit(db, actor=actor, target=target, scope="documents_list",
                          target_resource_type="source", target_resource_id=source.id,
                          details={"count": len(items)})
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


def _support_document(db: Session, *, target: User, source_id: UUID, document_id: UUID) -> Document:
    document = db.scalar(select(Document).join(Source, Source.id == Document.source_id).where(
        Document.id == document_id, Document.source_id == source_id,
        Document.organization_id == target.organization_id,
        Source.organization_id == target.organization_id, Source.owner_user_id == target.id,
    ))
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return document


@router.get("/support/users/{user_id}/sources/{source_id}/documents/{document_id}/markdown",
            response_class=PlainTextResponse)
def get_support_markdown(
    user_id: UUID, source_id: UUID, document_id: UUID, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> PlainTextResponse:
    target = _support_target_user(db, user_id)
    document = _support_document(db, target=target, source_id=source_id, document_id=document_id)
    _support_access_audit(db, actor=actor, target=target, scope="document_markdown_read",
                          target_resource_type="document", target_resource_id=document.id)
    db.commit()
    if not document.content:
        raise HTTPException(status_code=404, detail="No extracted Markdown is available for this document.")
    return PlainTextResponse(content=document.content, media_type="text/markdown; charset=utf-8")


@router.get("/support/users/{user_id}/sources/{source_id}/documents/{document_id}/original")
def get_support_original(
    user_id: UUID, source_id: UUID, document_id: UUID, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> Response:
    target = _support_target_user(db, user_id)
    document = _support_document(db, target=target, source_id=source_id, document_id=document_id)
    conversion = db.scalar(select(DocumentConversion).where(
        DocumentConversion.organization_id == target.organization_id,
        DocumentConversion.document_id == document.id,
        DocumentConversion.storage_path.is_not(None),
    ).order_by(DocumentConversion.created_at.desc()))
    _support_access_audit(db, actor=actor, target=target, scope="document_original_read",
                          target_resource_type="document", target_resource_id=document.id)
    db.commit()
    if conversion is None or not conversion.storage_path:
        raise HTTPException(status_code=404, detail="No retained original exists for this document.")
    try:
        content = get_store().get(organization_id=target.organization_id,
                                  owner_user_id=target.id,
                                  storage_path=conversion.storage_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="The retained original file is unavailable.") from None
    filename = (conversion.original_filename or document.title).replace("\r", "").replace("\n", "").replace('"', "'")
    disposition = "attachment; filename*=UTF-8''" + quote(filename, safe="")
    return Response(content=content, media_type=conversion.source_mime_type or "application/octet-stream",
                    headers={"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"})


@router.get("/support/users/{user_id}/knowledge")
def get_support_knowledge(
    user_id: UUID, p: PaginationParams = Depends(), actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    target = _support_target_user(db, user_id)
    stmt = select(KnowledgeObject).where(
        KnowledgeObject.organization_id == target.organization_id,
        KnowledgeObject.owner_user_id == target.id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    knowledge = db.scalars(stmt.order_by(KnowledgeObject.updated_at.desc(), KnowledgeObject.id)
                            .limit(p.limit).offset(p.offset)).all()
    items = [{
        "id": str(item.id), "canonical_name": item.canonical_name, "slug": item.slug,
        "object_type": item.object_type, "description": item.description,
        "status": getattr(item.status, "value", item.status), "language": item.language,
        "version": item.version, "created_at": item.created_at, "updated_at": item.updated_at,
    } for item in knowledge]
    _support_access_audit(db, actor=actor, target=target, scope="knowledge_list",
                          details={"count": len(items)})
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.post("/support/users/{user_id}/knowledge", response_model=KnowledgeObjectRead, status_code=201)
def create_support_knowledge(
    user_id: UUID, payload: KnowledgeObjectCreate, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    """Create a draft Knowledge object assigned to the selected user, with the administrator as audit actor."""
    from app.services import knowledge_service

    target = _support_target_user(db, user_id)
    try:
        item = knowledge_service.create_knowledge_object(
            db, organization_id=target.organization_id, canonical_name=payload.canonical_name,
            slug=payload.slug, object_type=payload.object_type, description=payload.description,
            language=payload.language, confidence=payload.confidence, actor_user_id=actor.id,
            owner_user_id=target.id, commit=False,
        )
    except knowledge_service.SlugConflictError:
        raise HTTPException(status_code=409, detail="A knowledge object with this slug already exists.") from None
    _support_access_audit(
        db, actor=actor, target=target, scope="knowledge_created",
        target_resource_type="knowledge_object", target_resource_id=item.id,
    )
    db.commit()
    db.refresh(item)
    return item


@router.patch("/support/users/{user_id}/knowledge/{knowledge_id}", response_model=KnowledgeObjectRead)
def update_support_knowledge(
    user_id: UUID, knowledge_id: UUID, payload: KnowledgeObjectUpdate,
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> KnowledgeObject:
    """Update a selected user's Knowledge metadata while preserving version history."""
    from app.services import knowledge_service

    target = _support_target_user(db, user_id)
    item = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=target.organization_id, user_id=target.id,
    )
    _support_access_audit(
        db, actor=actor, target=target, scope="knowledge_updated",
        target_resource_type="knowledge_object", target_resource_id=item.id,
    )
    return knowledge_service.update_knowledge_object(
        db, obj=item, canonical_name=payload.canonical_name, description=payload.description,
        status=payload.status, language=payload.language, confidence=payload.confidence,
        public_visibility=payload.public_visibility, ai_visibility=payload.ai_visibility,
        change_summary=payload.change_summary, actor_user_id=actor.id, category_id=payload.category_id,
    )


@router.delete("/support/users/{user_id}/knowledge/{knowledge_id}", response_model=KnowledgeObjectRead)
def archive_support_knowledge(
    user_id: UUID, knowledge_id: UUID, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    """Archive a selected user's Knowledge object without erasing its history or evidence."""
    from app.services import knowledge_service

    target = _support_target_user(db, user_id)
    item = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=target.organization_id, user_id=target.id,
    )
    _support_access_audit(
        db, actor=actor, target=target, scope="knowledge_archived",
        target_resource_type="knowledge_object", target_resource_id=item.id,
    )
    return knowledge_service.archive_knowledge_object(db, obj=item, actor_user_id=actor.id)


@router.get("/support/users/{user_id}/knowledge/{knowledge_id}")
def get_support_knowledge_detail(
    user_id: UUID, knowledge_id: UUID, p: PaginationParams = Depends(),
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """Read one user's Knowledge object, provenance, gaps, conflicts and version history."""
    from fastapi.encoders import jsonable_encoder

    from app.schemas.knowledge_gap import KnowledgeGapRead
    from app.schemas.knowledge_object import KnowledgeObjectRead
    from app.schemas.knowledge_version import KnowledgeVersionRead
    from app.services import conflict_service, knowledge_gap_service, knowledge_service, provenance_service

    target = _support_target_user(db, user_id)
    item = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=target.organization_id, user_id=target.id,
    )
    provenance = provenance_service.get_knowledge_provenance(
        db, ko_id=item.id, org_id=target.organization_id, user_id=target.id,
        limit=p.limit, offset=p.offset,
    )
    versions = knowledge_service.list_knowledge_versions(
        db, knowledge_object_id=item.id, organization_id=target.organization_id, user_id=target.id,
    )
    gaps, gap_total = knowledge_gap_service.list_knowledge_gaps(
        db, organization_id=target.organization_id, user_id=target.id,
        knowledge_object_id=item.id, status=None, limit=p.limit, offset=0,
    )
    conflict_total, conflicts = conflict_service.list_conflicts(
        db, organization_id=target.organization_id, user_id=target.id,
        status=None, claim_id=None, knowledge_object_id=item.id,
        limit=p.limit, offset=0,
    )
    knowledge_data = KnowledgeObjectRead.model_validate(item).model_dump(mode="json")
    version_data = [KnowledgeVersionRead.model_validate(version).model_dump(mode="json") for version in versions]
    gap_data = [KnowledgeGapRead.model_validate(gap).model_dump(mode="json") for gap in gaps]
    conflict_data = [conflict_service.out(conflict) for conflict in conflicts]
    _support_access_audit(
        db, actor=actor, target=target, scope="knowledge_detail_read",
        target_resource_type="knowledge_object", target_resource_id=item.id,
        details={
            "claim_offset": p.offset, "claim_limit": p.limit, "gap_offset": 0, "conflict_offset": 0,
            "gap_count": len(gap_data), "conflict_count": len(conflict_data),
        },
    )
    db.commit()
    return jsonable_encoder({
        "knowledge_object": knowledge_data,
        "provenance": provenance,
        "versions": version_data,
        "gaps": {"items": gap_data, "total": gap_total, "limit": p.limit, "offset": p.offset},
        "conflicts": {"items": conflict_data, "total": conflict_total, "limit": p.limit, "offset": p.offset},
    })


@router.post("/support/users/{user_id}/knowledge/{knowledge_id}/conflicts/{conflict_id}/review")
def review_support_knowledge_conflict(
    user_id: UUID, knowledge_id: UUID, conflict_id: UUID, payload: SupportConflictReviewIn,
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """Review a selected user's evidence conflict as the platform administrator."""
    from app.services import conflict_service, knowledge_service

    target = _support_target_user(db, user_id)
    item = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=target.organization_id, user_id=target.id,
    )
    conflict = conflict_service.get_conflict(
        db, organization_id=target.organization_id, conflict_id=conflict_id, user_id=target.id,
    )
    if conflict.knowledge_object_id != item.id:
        raise HTTPException(status_code=404, detail="Conflict not found.")
    result = conflict_service.review(
        db, organization_id=target.organization_id, conflict_id=conflict.id,
        status=payload.status, note=payload.note, actor_user_id=actor.id, user_id=target.id, commit=False,
    )
    _support_access_audit(
        db, actor=actor, target=target, scope="knowledge_conflict_review",
        target_resource_type="evidence_conflict", target_resource_id=conflict.id,
        details={"status": payload.status},
    )
    db.commit()
    return result


@router.patch("/support/users/{user_id}/knowledge/{knowledge_id}/gaps/{gap_id}")
def update_support_knowledge_gap(
    user_id: UUID, knowledge_id: UUID, gap_id: UUID, payload: KnowledgeGapUpdate,
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """Update an ordinary gap for the selected user; conflict-linked gaps use conflict review."""
    from app.schemas.knowledge_gap import KnowledgeGapRead
    from app.security.chat_ownership import require_chat_gap_owner
    from app.services import knowledge_gap_service, knowledge_service

    target = _support_target_user(db, user_id)
    item = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=target.organization_id, user_id=target.id,
    )
    gap = knowledge_gap_service.get_knowledge_gap_or_404(
        db, gap_id=gap_id, organization_id=target.organization_id, user_id=target.id,
    )
    require_chat_gap_owner(
        db, organization_id=target.organization_id, gap_id=gap.id, user_id=target.id,
    )
    if gap.knowledge_object_id != item.id:
        raise HTTPException(status_code=404, detail="Knowledge gap not found.")
    result = knowledge_gap_service.update_knowledge_gap(
        db, gap=gap, description=payload.description, priority=payload.priority,
        status=payload.status, recommended_action=payload.recommended_action, actor_user_id=actor.id, commit=False,
    )
    _support_access_audit(
        db, actor=actor, target=target, scope="knowledge_gap_update",
        target_resource_type="knowledge_gap", target_resource_id=gap.id,
        details={"status": result.status.value, "priority": result.priority.value},
    )
    db.commit()
    return KnowledgeGapRead.model_validate(result).model_dump(mode="json")


@router.get("/support/users/{user_id}/conversations")
def get_support_conversations(
    user_id: UUID, p: PaginationParams = Depends(),
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """List conversations owned by one selected user; every read is attributed to the platform administrator."""
    from app.models.conversation import Conversation
    from app.services import chat_service

    target = _support_target_user(db, user_id)
    stmt = select(Conversation).where(
        Conversation.organization_id == target.organization_id, Conversation.user_id == target.id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(
        Conversation.last_message_at.desc().nullslast(), Conversation.id.desc(),
    ).limit(p.limit).offset(p.offset)).all()
    items = [chat_service.conversation_out(row) for row in rows]
    _support_access_audit(
        db, actor=actor, target=target, scope="chat_conversations_list",
        details={"count": len(rows), "offset": p.offset},
    )
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.get("/support/users/{user_id}/conversations/{conversation_id}/messages")
def get_support_conversation_messages(
    user_id: UUID, conversation_id: UUID, p: PaginationParams = Depends(),
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """Read the selected user's transcript with stored answer state and citations."""
    from app.models.conversation import Conversation, ConversationMessage
    from app.services import chat_service

    target = _support_target_user(db, user_id)
    conversation = db.scalar(select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.organization_id == target.organization_id,
        Conversation.user_id == target.id,
    ))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    stmt = select(ConversationMessage).where(
        ConversationMessage.organization_id == target.organization_id,
        ConversationMessage.conversation_id == conversation.id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(ConversationMessage.position.asc())
                      .limit(p.limit).offset(p.offset)).all()
    items = [chat_service.message_out(db, row) for row in rows]
    _support_access_audit(
        db, actor=actor, target=target, scope="chat_messages_read",
        target_resource_type="conversation", target_resource_id=conversation.id,
        details={"count": len(rows), "offset": p.offset},
    )
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.get("/support/users/{user_id}/conversations/{conversation_id}/uploads")
def get_support_conversation_uploads(
    user_id: UUID, conversation_id: UUID, p: PaginationParams = Depends(),
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """List private files attached to the selected user's conversation without returning their bytes."""
    from app.models.conversation import Conversation, ConversationUpload

    target = _support_target_user(db, user_id)
    conversation = db.scalar(select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.organization_id == target.organization_id,
        Conversation.user_id == target.id,
    ))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    stmt = select(
        ConversationUpload.id, ConversationUpload.filename, ConversationUpload.created_at,
        func.length(ConversationUpload.content).label("byte_size"),
    ).where(
        ConversationUpload.organization_id == target.organization_id,
        ConversationUpload.conversation_id == conversation.id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(ConversationUpload.created_at.desc(), ConversationUpload.id.desc())
                      .limit(p.limit).offset(p.offset)).all()
    items = [{"id": str(row.id), "filename": row.filename, "created_at": row.created_at,
              "byte_size": row.byte_size} for row in rows]
    _support_access_audit(
        db, actor=actor, target=target, scope="chat_uploads_list",
        target_resource_type="conversation", target_resource_id=conversation.id,
        details={"count": len(rows), "offset": p.offset},
    )
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.get("/support/users/{user_id}/conversations/{conversation_id}/uploads/{upload_id}")
def download_support_conversation_upload(
    user_id: UUID, conversation_id: UUID, upload_id: UUID,
    actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> Response:
    """Download a private chat attachment after checking both its owner and organization."""
    from app.models.conversation import Conversation, ConversationUpload

    target = _support_target_user(db, user_id)
    conversation = db.scalar(select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.organization_id == target.organization_id,
        Conversation.user_id == target.id,
    ))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    upload = db.scalar(select(ConversationUpload).where(
        ConversationUpload.id == upload_id,
        ConversationUpload.organization_id == target.organization_id,
        ConversationUpload.conversation_id == conversation.id,
    ))
    if upload is None:
        raise HTTPException(status_code=404, detail="Conversation attachment not found.")
    _support_access_audit(
        db, actor=actor, target=target, scope="chat_upload_read",
        target_resource_type="conversation_upload", target_resource_id=upload.id,
    )
    db.commit()
    filename = (upload.filename or "attachment").replace("\r", "").replace("\n", "").replace('"', "'")
    return Response(
        content=upload.content, media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
                 "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/support/users/{user_id}/conversations/{conversation_id}", status_code=204)
def delete_support_conversation(
    user_id: UUID, conversation_id: UUID, actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> Response:
    """Delete a selected user's conversation with the shared chat cleanup path."""
    from app.models.conversation import Conversation
    from app.services.chat_deletion_service import delete_locked_conversation

    target = _support_target_user(db, user_id)
    conversation = db.scalar(select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.organization_id == target.organization_id,
        Conversation.user_id == target.id,
    ).with_for_update())
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    _support_access_audit(
        db, actor=actor, target=target, scope="conversation_deleted",
        target_resource_type="conversation", target_resource_id=conversation.id,
    )
    delete_locked_conversation(db, conversation, actor_id=actor.id, actor_kind="platform_admin")
    db.commit()
    return Response(status_code=204)


@router.get("/support/users/{user_id}/audit")
def get_support_audit(
    user_id: UUID, p: PaginationParams = Depends(), actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    target = _support_target_user(db, user_id)
    stmt = select(AuditLog).where(
        AuditLog.organization_id == target.organization_id,
        AuditLog.resource_type == "support_access",
        AuditLog.resource_id == target.id,
        AuditLog.action.like("support_access.%"),
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(AuditLog.created_at.desc(), AuditLog.id)
                      .limit(p.limit).offset(p.offset)).all()
    _support_access_audit(db, actor=actor, target=target, scope="audit_read",
                          details={"count": len(rows)})
    db.commit()
    return {"items": [{
        "id": str(item.id), "actor_user_id": str(item.user_id) if item.user_id else None,
        "action": item.action, "scope": (item.new_value or {}).get("scope"),
        "target_resource_type": (item.new_value or {}).get("target_resource_type"),
        "target_resource_id": (item.new_value or {}).get("target_resource_id"),
        "created_at": item.created_at,
    } for item in rows], "total": total, "limit": p.limit, "offset": p.offset}




@router.get("/support/users/{user_id}/sessions")
def get_support_sessions(
    user_id: UUID, p: PaginationParams = Depends(), actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """Return redacted browser/native session history; refresh-token hashes are never returned."""
    target = _support_target_user(db, user_id)
    stmt = select(AuthSession).where(
        AuthSession.organization_id == target.organization_id,
        AuthSession.user_id == target.id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(AuthSession.created_at.desc(), AuthSession.id.desc())
                      .limit(p.limit).offset(p.offset)).all()
    _support_access_audit(db, actor=actor, target=target, scope="session_history_read",
                          details={"count": len(rows)})
    db.commit()
    now = datetime.now(timezone.utc)
    items = []
    for session in rows:
        state = session.revoked_reason or ("expired" if session.expires_at <= now else "active")
        items.append({
            "id": str(session.id),
            "session_kind": session.session_kind,
            "state": state,
            "started_at": session.created_at,
            "last_used_at": session.last_used_at,
            "expires_at": session.expires_at,
            "revoked_at": session.revoked_at,
            "user_agent": session.user_agent,
            "ip": session.ip,
            "keep_signed_in": session.keep_signed_in,
        })
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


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


@router.post("/support/users/{user_id}/sessions/revoke")
def revoke_support_sessions(
    user_id: UUID, actor: User = PlatformAdmin, db: Session = Depends(get_db),
) -> dict:
    """Revoke refresh sessions and invalidate every currently issued access token for a user."""
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == actor.id:
        raise HTTPException(status_code=409, detail="Administrators cannot revoke their own session from this action.")
    now = datetime.now(timezone.utc)
    sessions = db.scalars(select(AuthSession).where(
        AuthSession.organization_id == target.organization_id,
        AuthSession.user_id == target.id,
        AuthSession.revoked_at.is_(None),
    ).with_for_update()).all()
    for session in sessions:
        session.revoked_at = now
        session.revoked_reason = "admin_revoked"
    target.auth_version += 1
    _support_access_audit(
        db, actor=actor, target=target, scope="sessions_revoked",
        details={"revoked_sessions": len(sessions), "auth_version": target.auth_version},
    )
    db.commit()
    return {"revoked_sessions": len(sessions), "access_tokens_invalidated": True}


class PlatformFinanceReviewIn(BaseModel):
    action: Literal["complete", "reject"]
    external_reference: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)

    model_config = {"extra": "forbid"}


@router.get("/billing/finance-requests")
def list_platform_finance_requests(
    p: PaginationParams = Depends(),
    q: str | None = Query(default=None, max_length=200),
    status_filter: Literal["pending", "completed", "rejected", "cancelled"] | None = Query(default=None, alias="status"),
    request_type: Literal["top_up", "withdrawal", "renewal"] | None = Query(default=None),
    actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """List finance requests across organizations without changing wallet balances."""
    from app.models.wallet_finance import WalletFinanceRequest

    stmt = (
        select(WalletFinanceRequest, Organization.name, Organization.slug, User.email)
        .join(Organization, Organization.id == WalletFinanceRequest.organization_id)
        .outerjoin(User, User.id == WalletFinanceRequest.requested_by_user_id)
    )
    if status_filter:
        stmt = stmt.where(WalletFinanceRequest.status == status_filter)
    if request_type:
        stmt = stmt.where(WalletFinanceRequest.request_type == request_type)
    query = (q or "").strip()
    if query:
        like = "%" + query + "%"
        stmt = stmt.where(or_(
            Organization.name.ilike(like),
            Organization.slug.ilike(like),
            cast(Organization.id, String).ilike(like),
            cast(WalletFinanceRequest.id, String).ilike(like),
            WalletFinanceRequest.public_reference.ilike(like),
            User.email.ilike(like),
        ))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(WalletFinanceRequest.created_at.desc(), WalletFinanceRequest.id)
        .limit(p.limit).offset(p.offset)
    ).all()
    items = []
    fields = (
        "id", "organization_id", "wallet_id", "requested_by_user_id", "request_type", "status",
        "amount_cents", "payment_amount_cents", "discount_cents", "currency", "public_reference",
        "billing_period", "due_at", "external_reference", "customer_note", "processed_by_user_id",
        "processed_at", "processing_note", "created_at", "closed_at",
    )
    for row, organization_name, organization_slug, requester_email in rows:
        item = {key: getattr(row, key) for key in fields}
        item.update({
            "organization_name": organization_name,
            "organization_slug": organization_slug,
            "requester_email": requester_email,
        })
        items.append(item)
    record_audit_log(
        db, organization_id=actor.organization_id, user_id=actor.id,
        action="platform_billing.finance_requests_read", resource_type="platform_billing",
        resource_id=None,
        new_value={"total": total, "returned": len(items), "status": status_filter,
                   "request_type": request_type, "filtered": bool(query)},
    )
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.post("/billing/finance-requests/{request_id}/review")
def review_platform_finance_request(
    request_id: UUID,
    body: PlatformFinanceReviewIn,
    actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """Reconcile a cross-organization request through the same locked ledger service as tenant reviews."""
    from app.models.wallet_finance import WalletFinanceRequest
    from app.services import wallet_finance_service

    organization_id = db.scalar(select(WalletFinanceRequest.organization_id).where(
        WalletFinanceRequest.id == request_id,
    ))
    if organization_id is None:
        raise HTTPException(status_code=404, detail="Wallet request not found.")
    return wallet_finance_service.review_finance_request(
        db, organization_id=organization_id, actor_user_id=actor.id, request_id=request_id,
        action=body.action, external_reference=body.external_reference, note=body.note,
    )


@router.get("/billing/organizations/{organization_id}/ledger")
def list_platform_wallet_ledger(
    organization_id: UUID,
    p: PaginationParams = Depends(),
    entry_type: str | None = Query(default=None, min_length=1, max_length=30),
    wallet_id: UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """Read an organization's append-only wallet ledger; ledger rows cannot be edited or deleted."""
    organization_name = db.scalar(select(Organization.name).where(Organization.id == organization_id))
    if organization_name is None:
        raise HTTPException(status_code=404, detail="Organization not found.")
    stmt = select(WalletLedgerEntry).where(WalletLedgerEntry.organization_id == organization_id)
    if wallet_id is not None:
        wallet_exists = db.scalar(select(Wallet.id).where(
            Wallet.id == wallet_id, Wallet.organization_id == organization_id,
        ))
        if wallet_exists is None:
            raise HTTPException(status_code=404, detail="Wallet not found in this organization.")
        stmt = stmt.where(WalletLedgerEntry.wallet_id == wallet_id)
    if entry_type:
        stmt = stmt.where(WalletLedgerEntry.entry_type == entry_type)
    query = (q or "").strip()
    if query:
        like = "%" + query + "%"
        stmt = stmt.where(or_(
            WalletLedgerEntry.entry_type.ilike(like),
            WalletLedgerEntry.reference.ilike(like),
            WalletLedgerEntry.note.ilike(like),
            cast(WalletLedgerEntry.id, String).ilike(like),
        ))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(WalletLedgerEntry.created_at.desc(), WalletLedgerEntry.id)
        .limit(p.limit).offset(p.offset)
    ).all()
    items = [{
        "id": str(row.id), "organization_id": str(row.organization_id),
        "wallet_id": str(row.wallet_id), "entry_type": row.entry_type,
        "amount_cents": row.amount_cents, "reservation_id": str(row.reservation_id) if row.reservation_id else None,
        "payment_id": str(row.payment_id) if row.payment_id else None,
        "reference": row.reference, "note": row.note, "created_at": row.created_at,
    } for row in rows]
    record_audit_log(
        db, organization_id=actor.organization_id, user_id=actor.id,
        action="platform_billing.wallet_ledger_read", resource_type="platform_billing",
        resource_id=None,
        new_value={"target_organization_id": str(organization_id), "organization_name": organization_name,
                   "total": total, "returned": len(items), "entry_type": entry_type, "filtered": bool(query)},
    )
    db.commit()
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset,
            "organization_id": str(organization_id), "organization_name": organization_name}


class LegacyWalletAllocationIn(BaseModel):
    user_id: UUID
    amount_cents: int = Field(gt=0)
    idempotency_key: str = Field(min_length=8, max_length=150)
    note: str = Field(min_length=8, max_length=1000)

    model_config = {"extra": "forbid"}


@router.post("/billing/legacy-wallets/{wallet_id}/allocations")
def allocate_legacy_wallet_balance(
    wallet_id: UUID,
    body: LegacyWalletAllocationIn,
    actor: User = PlatformAdmin,
    db: Session = Depends(get_db),
) -> dict:
    """Move legacy credit to one explicitly selected user with a balanced, idempotent audit trail."""
    from app.services import billing_service, wallet_finance_service

    billing_service._amount(body.amount_cents)
    source = db.scalar(select(Wallet).where(Wallet.id == wallet_id, Wallet.owner_user_id.is_(None)))
    if source is None:
        raise HTTPException(status_code=404, detail="Unallocated legacy wallet not found.")
    target = db.scalar(select(User).where(
        User.id == body.user_id, User.organization_id == source.organization_id,
        User.status == UserStatus.ACTIVE, User.deleted_at.is_(None),
    ))
    if target is None:
        raise HTTPException(status_code=404, detail="Active user not found in the wallet organization.")
    destination = billing_service.wallet(db, source.organization_id, target.id)
    source_id, destination_id = source.id, destination.id
    locked_rows = db.scalars(
        select(Wallet).where(Wallet.id.in_((source_id, destination_id)))
        .order_by(Wallet.id).with_for_update()
    ).all()
    locked = {row.id: row for row in locked_rows}
    source, destination = locked.get(source_id), locked.get(destination_id)
    if source is None or destination is None or source.owner_user_id is not None or destination.owner_user_id != target.id:
        db.rollback()
        raise HTTPException(status_code=409, detail="Wallet ownership changed; reload and retry.")
    if source.currency != destination.currency:
        db.rollback()
        raise HTTPException(status_code=409, detail="Legacy and personal wallet currencies must match.")

    key_out = "legacy-allocation:" + body.idempotency_key + ":out"
    key_in = "legacy-allocation:" + body.idempotency_key + ":in"
    prior = db.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == source.organization_id,
        WalletLedgerEntry.idempotency_key.in_((key_out, key_in)),
    )).all()
    if prior:
        by_key = {row.idempotency_key: row for row in prior}
        if (len(prior) == 2 and key_out in by_key and key_in in by_key
            and by_key[key_out].wallet_id == source.id
            and by_key[key_out].amount_cents == -body.amount_cents
            and by_key[key_in].wallet_id == destination.id
            and by_key[key_in].amount_cents == body.amount_cents):
            db.rollback()
            return {"status": "completed", "idempotent_replay": True,
                    "source_wallet_id": str(source.id), "wallet_id": str(destination.id),
                    "user_id": str(target.id), "amount_cents": body.amount_cents,
                    "currency": destination.currency}
        db.rollback()
        raise HTTPException(status_code=409, detail="This allocation key was already used with different details.")

    if billing_service.balances(db, source)["available_cents"] < body.amount_cents:
        db.rollback()
        raise HTTPException(status_code=402, detail="Insufficient unallocated legacy balance.")
    note = body.note.strip()
    if len(note) < 8:
        db.rollback()
        raise HTTPException(status_code=422, detail="Add a reason for this balance allocation.")
    reference = "legacy-wallet-allocation:" + body.idempotency_key
    billing_service._entry(
        db, source, "manual_adjustment", -body.amount_cents, key_out,
        reference=reference, note="Allocation out: " + note,
    )
    billing_service._entry(
        db, destination, "manual_adjustment", body.amount_cents, key_in,
        reference=reference, note="Allocation in: " + note,
    )
    wallet_finance_service._notify(
        db, organization_id=target.organization_id, user_id=target.id, request_id=None,
        notification_type="wallet_legacy_credit", title="Wallet balance allocated",
        body=f"{body.amount_cents / 100:.2f} {destination.currency} was allocated to your personal wallet.",
        idempotency_key="legacy-allocation:" + body.idempotency_key + ":notice",
    )
    record_audit_log(
        db, organization_id=actor.organization_id, user_id=actor.id,
        action="platform_billing.legacy_balance_allocated", resource_type="platform_billing",
        resource_id=source.id,
        new_value={"target_organization_id": str(target.organization_id), "target_user_id": str(target.id),
                   "source_wallet_id": str(source.id), "destination_wallet_id": str(destination.id),
                   "amount_cents": body.amount_cents, "currency": destination.currency,
                   "reference": reference, "note": note},
    )
    db.commit()
    return {"status": "completed", "idempotent_replay": False,
            "source_wallet_id": str(source.id), "wallet_id": str(destination.id),
            "user_id": str(target.id), "amount_cents": body.amount_cents,
            "currency": destination.currency}
