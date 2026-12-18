"""Explicit, auditable sharing of a knowledge object with another chat user.

Sharing grants recipient chat access to the knowledge object's evidence-backed
answers. It never grants access to the owner's source files or dashboard CRUD.
"""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.enums import UserStatus
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_object_share import KnowledgeObjectShare
from app.models.user import User
from app.services.audit import record_audit_log
from app.services.knowledge_service import get_knowledge_object_or_404


def _share_out(row: KnowledgeObjectShare, recipient: User) -> dict:
    return {
        "id": str(row.id),
        "knowledge_object_id": str(row.knowledge_object_id),
        "recipient_user_id": str(recipient.id),
        "recipient_email": recipient.email,
        "recipient_name": recipient.name,
        "created_at": row.created_at,
        "revoked_at": row.revoked_at,
        "active": row.revoked_at is None,
    }


def list_owned_shares(db: Session, *, organization_id: UUID, user_id: UUID,
                      knowledge_object_id: UUID) -> list[dict]:
    get_knowledge_object_or_404(
        db, object_id=knowledge_object_id, organization_id=organization_id, user_id=user_id,
    )
    rows = db.execute(select(KnowledgeObjectShare, User).join(
        User, User.id == KnowledgeObjectShare.recipient_user_id,
    ).where(
        KnowledgeObjectShare.organization_id == organization_id,
        KnowledgeObjectShare.knowledge_object_id == knowledge_object_id,
        KnowledgeObjectShare.owner_user_id == user_id,
    ).order_by(KnowledgeObjectShare.created_at, KnowledgeObjectShare.id)).all()
    return [_share_out(row, recipient) for row, recipient in rows]


def grant_knowledge_share(db: Session, *, organization_id: UUID, owner_user_id: UUID,
                          knowledge_object_id: UUID, recipient_email: str) -> dict:
    obj = get_knowledge_object_or_404(
        db, object_id=knowledge_object_id, organization_id=organization_id, user_id=owner_user_id,
    )
    recipient = db.scalar(select(User).where(
        User.organization_id == organization_id,
        func.lower(User.email) == recipient_email.strip().casefold(),
        User.status == UserStatus.ACTIVE,
        User.deleted_at.is_(None),
    ))
    if recipient is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="An active account with that email was not found in your workspace.")
    if recipient.id == owner_user_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="You already own this knowledge object.")

    row = db.scalar(select(KnowledgeObjectShare).where(
        KnowledgeObjectShare.organization_id == organization_id,
        KnowledgeObjectShare.knowledge_object_id == obj.id,
        KnowledgeObjectShare.owner_user_id == owner_user_id,
        KnowledgeObjectShare.recipient_user_id == recipient.id,
    ).with_for_update())
    if row is None:
        row = KnowledgeObjectShare(
            organization_id=organization_id,
            knowledge_object_id=obj.id,
            owner_user_id=owner_user_id,
            recipient_user_id=recipient.id,
        )
        db.add(row)
    elif row.revoked_at is not None:
        row.revoked_at = None

    db.flush()
    record_audit_log(
        db, organization_id=organization_id, user_id=owner_user_id,
        action="knowledge_object.share_granted", resource_type="knowledge_object_share", resource_id=row.id,
        new_value={"knowledge_object_id": str(obj.id), "recipient_user_id": str(recipient.id),
                   "scope": "chat_answers"},
    )
    db.commit()
    db.refresh(row)
    return _share_out(row, recipient)


def revoke_knowledge_share(db: Session, *, organization_id: UUID, owner_user_id: UUID,
                           knowledge_object_id: UUID, share_id: UUID) -> None:
    row = db.scalar(select(KnowledgeObjectShare).where(
        KnowledgeObjectShare.id == share_id,
        KnowledgeObjectShare.organization_id == organization_id,
        KnowledgeObjectShare.knowledge_object_id == knowledge_object_id,
        KnowledgeObjectShare.owner_user_id == owner_user_id,
    ).with_for_update())
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Share not found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(timezone.utc)
        record_audit_log(
            db, organization_id=organization_id, user_id=owner_user_id,
            action="knowledge_object.share_revoked", resource_type="knowledge_object_share", resource_id=row.id,
            new_value={"knowledge_object_id": str(knowledge_object_id),
                       "recipient_user_id": str(row.recipient_user_id), "scope": "chat_answers"},
        )
        db.commit()


def list_shared_with_user(db: Session, *, organization_id: UUID, recipient_user_id: UUID) -> list[dict]:
    rows = db.execute(select(KnowledgeObjectShare, KnowledgeObject, User).join(
        KnowledgeObject, KnowledgeObject.id == KnowledgeObjectShare.knowledge_object_id,
    ).join(User, User.id == KnowledgeObjectShare.owner_user_id).where(
        KnowledgeObjectShare.organization_id == organization_id,
        KnowledgeObjectShare.recipient_user_id == recipient_user_id,
        KnowledgeObjectShare.revoked_at.is_(None),
        KnowledgeObject.owner_user_id == KnowledgeObjectShare.owner_user_id,
        User.organization_id == organization_id,
        User.status == UserStatus.ACTIVE,
        User.deleted_at.is_(None),
    ).order_by(KnowledgeObjectShare.created_at.desc(), KnowledgeObject.id)).all()
    return [{
        "share_id": str(share.id),
        "knowledge_object_id": str(obj.id),
        "canonical_name": obj.canonical_name,
        "object_type": obj.object_type,
        "language": obj.language,
        "owner_name": owner.name,
        "shared_at": share.created_at,
    } for share, obj, owner in rows]
