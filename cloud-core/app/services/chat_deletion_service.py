"""Shared deletion path for a chat owner's request and automatic retention."""

import logging
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.conversation import ChatSettings, Conversation, ConversationUpload
from app.services import ai_job_service, chat_research_service, research_task_service
from app.services.audit import record_audit_log

logger = logging.getLogger(__name__)


def delete_locked_conversation(
    db: Session, conversation: Conversation, *, actor_id: UUID | None, actor_kind: str | None = None,
) -> None:
    """Stage deletion and cleanup while the caller holds the conversation row lock."""
    scope = dict(organization_id=conversation.organization_id, user_id=conversation.user_id,
                 conversation_id=conversation.id)
    purged_jobs = ai_job_service.purge_conversation_job_content(db, **scope)
    cancelled, research_purged = research_task_service.clean_conversation_tasks(db, **scope)
    redacted_projects = chat_research_service.redact_conversation_project_text(db, **scope)
    record_audit_log(
        db, organization_id=conversation.organization_id, user_id=actor_id,
        action="chat.conversation_deleted", resource_type="conversation", resource_id=conversation.id,
        old_value={"message_count": conversation.message_count},
        new_value={"reason": "retention" if actor_id is None else (actor_kind or "user"),
                   "research_tasks_cancelled": cancelled, "research_tasks_purged": research_purged,
                   "research_projects_redacted": redacted_projects, "ai_jobs_purged": purged_jobs},
    )
    db.delete(conversation)


def purge_expired_conversations(db: Session, *, now: datetime | None = None, limit: int = 100) -> dict[str, int]:
    """Process one bounded page of expirations, committing each conversation separately."""
    now = now or datetime.now(timezone.utc)
    latest_upload = select(func.max(ConversationUpload.created_at)).where(
        ConversationUpload.conversation_id == Conversation.id,
        ConversationUpload.organization_id == Conversation.organization_id,
    ).correlate(Conversation).scalar_subquery()
    activity = func.greatest(Conversation.created_at, Conversation.updated_at,
                             Conversation.last_message_at, latest_upload)
    eligible = select(Conversation.id).join(
        ChatSettings, ChatSettings.organization_id == Conversation.organization_id,
    ).where(
        ChatSettings.retention_days.is_not(None),
        func.extract("epoch", now - activity) >= cast(ChatSettings.retention_days, BigInteger) * 86400,
    )
    candidates = list(db.scalars(eligible.order_by(activity, Conversation.id).limit(limit)))
    deleted = failed = 0
    for conversation_id in candidates:
        try:
            conversation = db.scalar(select(Conversation).where(
                Conversation.id == conversation_id,
            ).with_for_update(skip_locked=True).execution_options(populate_existing=True))
            # A new upload or setting change may have committed after the first scan.
            if conversation is None or db.scalar(eligible.where(
                Conversation.id == conversation_id,
            ).with_for_update(read=True, of=ChatSettings)) is None:
                db.rollback()
                continue
            delete_locked_conversation(db, conversation, actor_id=None)
            db.commit()
            deleted += 1
        except SQLAlchemyError as error:
            db.rollback()
            failed += 1
            logger.warning("chat retention could not delete %s (%s)", conversation_id, type(error).__name__)
    return {"deleted": deleted, "failed": failed}
