"""
Carrying out an approved chat research request — master prompt §13.6 steps 5-9 (ADR-130).

ADR-128 stopped at step 4: the chat could detect a gap, propose a scope and record a decision, but
nothing ever acted on that decision. A request sat at `approved` for ever. This is the part that
acts on it.

WHAT THIS IS NOT
It is not a research engine. The project already has one — `research_projects` → `research_tasks`,
executed by whatever `ResearchProvider` is registered — and §18 is explicit that there must be
exactly one and that a missing provider is reported, never simulated. So an approved request creates
a real project and task through the existing services and hands them to the existing worker. If no
provider is configured, the task honestly ends `NOT_CONFIGURED`, and so does the request: the user is
told that no research could be performed, which is the truth, instead of being left with a request
that silently goes nowhere.

THE FIVE STEPS
  5. perform      a ResearchProject + ResearchTask are created and executed
  6. register     whatever sources the task produced are counted on the request
  7. reconcile    the question is retrieved again, against the knowledge base as it now stands
  8. re-answer    only if something actually changed, a new assistant turn answers the question
  9. report       the request ends `completed` or `failed`, and a failure always says why

Step 8 is deliberately conditional. Re-answering an unchanged knowledge base would spend a model
call to produce the same answer and present it as progress. When nothing was added, the request
completes and says so — `sources_added = 0`, no re-answer, and the original answer stands.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from app.models.conversation import (
    Conversation, ConversationCitation, ConversationMessage, ConversationResearchRequest,
)
from app.models.enums import (
    ResearchMode, ResearchProjectStatus, ResearchReferenceType, ResearchTaskStatus,
)
from app.models.research_project import ResearchProject
from app.models.research_task import ResearchTask
from app.models.research_task_reference import ResearchTaskReference
from app.models.source import Source
from app.models.user import User
from app.services import chat_service, research_project_service, research_task_service
from app.services.audit import record_audit_log

logger = logging.getLogger(__name__)

# One task per request. The chat asks one question; splitting it into a plan of sub-tasks is what the
# research planner is for, and a chat gap does not carry enough intent to justify one.
TASK_TYPE = "chat_knowledge_gap"


class _ConversationDeleted(Exception):
    """The conversation was removed while its research was in flight."""


class _OnlineResearchRevoked(Exception):
    """Online research consent was revoked while this request was queued or running."""


class _ResearchLeaseLost(Exception):
    """A newer worker acquired the request lease."""


class _ResearchRetryLater(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fail(
    db: Session,
    req: ConversationResearchRequest,
    reason: str,
    *,
    lease_owner: UUID,
) -> ConversationResearchRequest:
    """Record a terminal failure only while this worker still owns the request lease."""
    changed = db.execute(
        update(ConversationResearchRequest)
        .where(
            ConversationResearchRequest.id == req.id,
            ConversationResearchRequest.organization_id == req.organization_id,
            ConversationResearchRequest.state == "running",
            ConversationResearchRequest.lease_owner == lease_owner,
        )
        .values(state="failed", error=reason, lease_owner=None, lease_expires_at=None)
        .returning(ConversationResearchRequest.id)
    ).scalar_one_or_none()
    if changed is None:
        db.rollback()
        raise _ResearchLeaseLost
    record_audit_log(db, organization_id=req.organization_id, user_id=req.user_id,
                     action="chat.research_failed", resource_type="conversation_research_request",
                     resource_id=req.id, new_value={"state": "failed", "error": "[private]"})
    db.commit()
    db.refresh(req)
    return req


def _complete(
    db: Session,
    req: ConversationResearchRequest,
    *,
    lease_owner: UUID,
    sources_added: int,
    reanswer_message_id: UUID | None = None,
    answer_state: str | None = None,
    saved_as_knowledge: bool = False,
) -> ConversationResearchRequest:
    """Complete only if cancellation or a newer lease has not won the race."""
    changed = db.execute(
        update(ConversationResearchRequest)
        .where(
            ConversationResearchRequest.id == req.id,
            ConversationResearchRequest.organization_id == req.organization_id,
            ConversationResearchRequest.state == "running",
            ConversationResearchRequest.lease_owner == lease_owner,
        )
        .values(
            state="completed",
            error=None,
            sources_added=sources_added,
            reanswer_message_id=reanswer_message_id,
            lease_owner=None,
            lease_expires_at=None,
        )
        .returning(ConversationResearchRequest.id)
    ).scalar_one_or_none()
    if changed is None:
        db.rollback()
        raise _ResearchLeaseLost
    record_audit_log(
        db, organization_id=req.organization_id, user_id=req.user_id,
        action="chat.research_completed", resource_type="conversation_research_request",
        resource_id=req.id,
        new_value={
            "state": "completed",
            "sources_added": sources_added,
            "reanswered": reanswer_message_id is not None,
            "answer_state": answer_state,
            "saved_as_knowledge": saved_as_knowledge,
        },
    )
    db.commit()
    db.refresh(req)
    return req


def _source_count(db: Session, task: ResearchTask) -> int:
    """How many sources this task actually put in front of the organisation. Counted from the
    reference rows the research layer wrote, not from the provider's own summary."""
    rows = db.execute(
        select(ResearchTaskReference.reference_id).where(
            ResearchTaskReference.research_task_id == task.id,
            ResearchTaskReference.reference_type == ResearchReferenceType.SOURCE,
        )
    ).scalars().all()
    return len({r for r in rows})


def _project_name(req: ConversationResearchRequest) -> str:
    return f"Chat question: {' '.join(req.question.split())[:80]}"


def _objective(req: ConversationResearchRequest) -> str:
    terms = ", ".join((req.proposed_scope or {}).get("terms", [])[:12])
    question = " ".join(req.question.split())[:600]
    return (f"Answer a workspace chat question that the knowledge base could not support: {question}"
            + (f"\n\nTerms the chat retrieved on: {terms}" if terms else ""))


def redact_conversation_project_text(db: Session, *, organization_id: UUID, user_id: UUID,
                                     conversation_id: UUID) -> int:
    """Remove verbatim chat-derived fields before their request links cascade."""
    exclusive_projects = research_task_service.exclusive_conversation_projects(
        organization_id=organization_id, user_id=user_id, conversation_id=conversation_id,
    )
    rows = db.execute(
        select(ResearchProject, ConversationResearchRequest).join(
            ConversationResearchRequest, ConversationResearchRequest.research_project_id == ResearchProject.id,
        ).where(
            ResearchProject.id.in_(exclusive_projects),
            ConversationResearchRequest.organization_id == organization_id,
            ConversationResearchRequest.user_id == user_id,
            ConversationResearchRequest.conversation_id == conversation_id,
        ).order_by(ResearchProject.id).with_for_update(of=ResearchProject)
        .execution_options(populate_existing=True)
    )
    redacted = set()
    for project, request in rows:
        if project.name == _project_name(request):
            project.name = "Deleted conversation research"
            redacted.add(project.id)
        if project.objective == _objective(request):
            project.objective = "Conversation research content removed."
            redacted.add(project.id)
    return len(redacted)


# A running request is owned by one worker lease. Expired leases are retried by the beat sweeper.
LEASE_SECONDS = 60 * 60
DISPATCH_RETRY_SECONDS = 60
MAX_RECOVERY_BATCH = 100


def _current_request(db: Session, *, request_id: UUID, organization_id: UUID) -> ConversationResearchRequest | None:
    return db.execute(select(ConversationResearchRequest).where(
        ConversationResearchRequest.id == request_id,
        ConversationResearchRequest.organization_id == organization_id,
    )).scalar_one_or_none()


def recover_requests(db: Session, *, limit: int = MAX_RECOVERY_BATCH) -> list[tuple[UUID, UUID]]:
    """Atomically claim a bounded batch for redispatch.

    Approved requests with a lost enqueue and running requests whose worker lease expired are eligible.
    Updating last_dispatched_at before leaving the transaction makes multiple beat processes safe.
    """
    now = _now()
    dispatch_cutoff = now - timedelta(seconds=DISPATCH_RETRY_SECONDS)
    eligible = or_(
        and_(
            ConversationResearchRequest.state == "approved",
            or_(
                ConversationResearchRequest.last_dispatched_at.is_(None),
                ConversationResearchRequest.last_dispatched_at <= dispatch_cutoff,
            ),
        ),
        and_(
            ConversationResearchRequest.state == "running",
            or_(
                ConversationResearchRequest.lease_expires_at.is_(None),
                ConversationResearchRequest.lease_expires_at <= now,
            ),
            or_(
                ConversationResearchRequest.last_dispatched_at.is_(None),
                ConversationResearchRequest.last_dispatched_at <= dispatch_cutoff,
            ),
        ),
    )
    requests = db.execute(
        select(ConversationResearchRequest)
        .where(eligible)
        .order_by(ConversationResearchRequest.created_at, ConversationResearchRequest.id)
        .limit(max(1, min(int(limit), MAX_RECOVERY_BATCH)))
        .with_for_update(skip_locked=True)
    ).scalars().all()
    for req in requests:
        req.last_dispatched_at = now
    db.commit()
    return [(req.id, req.organization_id) for req in requests]


def run(db: Session, *, req: ConversationResearchRequest, actor: User | None = None,
        provider=None) -> ConversationResearchRequest | None:  # noqa: ANN001
    """Claim and carry out one approved request, or resume one after its worker lease expired."""
    request_id, organization_id = req.id, req.organization_id
    actor_user_id = actor.id if actor is not None else req.user_id
    initial_state = req.state
    lease_owner = uuid4()
    now = _now()
    claim = db.execute(
        update(ConversationResearchRequest)
        .where(
            ConversationResearchRequest.id == request_id,
            ConversationResearchRequest.organization_id == organization_id,
            or_(
                ConversationResearchRequest.state == "approved",
                and_(
                    ConversationResearchRequest.state == "running",
                    or_(
                        ConversationResearchRequest.lease_expires_at.is_(None),
                        ConversationResearchRequest.lease_expires_at <= now,
                    ),
                ),
            ),
        )
        .values(
            state="running",
            lease_owner=lease_owner,
            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
        )
        .returning(ConversationResearchRequest)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if claim is None:
        db.rollback()
        return _current_request(db, request_id=request_id, organization_id=organization_id)

    record_audit_log(
        db, organization_id=organization_id, user_id=req.user_id,
        action="chat.research_started", resource_type="conversation_research_request",
        resource_id=request_id,
        new_value={"state": "running", "recovered": initial_state == "running"},
    )
    db.commit()
    db.refresh(claim)
    req = claim

    def check_write_allowed() -> None:
        # Renew and fence the lease before every durable phase and immediately after provider work.
        renewed = db.execute(
            update(ConversationResearchRequest)
            .where(
                ConversationResearchRequest.id == request_id,
                ConversationResearchRequest.organization_id == organization_id,
                ConversationResearchRequest.state == "running",
                ConversationResearchRequest.lease_owner == lease_owner,
            )
            .values(lease_expires_at=_now() + timedelta(seconds=LEASE_SECONDS))
            .returning(ConversationResearchRequest.id)
        ).scalar_one_or_none()
        if renewed is None:
            db.rollback()
            raise _ResearchLeaseLost
        db.commit()

        conversation_exists = db.execute(
            select(Conversation.id).where(
                Conversation.id == req.conversation_id,
                Conversation.organization_id == organization_id,
                Conversation.user_id == req.user_id,
            ).with_for_update()
        ).scalar_one_or_none()
        if conversation_exists is None:
            raise _ConversationDeleted
        settings = chat_service.get_settings(db, organization_id)
        if (settings is None or settings.online_research == "disabled"
                or not chat_service.online_search_enabled(db, req.user_id)):
            raise _OnlineResearchRevoked

    try:
        return _run_active(db, req, actor_user_id, provider, check_write_allowed, lease_owner)
    except _ResearchLeaseLost:
        db.rollback()
        return _current_request(db, request_id=request_id, organization_id=organization_id)
    except _ConversationDeleted:
        db.rollback()
        logger.info("chat research %s stopped because its conversation was deleted", request_id)
        return None
    except _OnlineResearchRevoked:
        db.rollback()
        current = db.execute(select(ConversationResearchRequest).where(
            ConversationResearchRequest.id == request_id,
            ConversationResearchRequest.organization_id == organization_id,
        ).with_for_update()).scalar_one_or_none()
        if current is None:
            return None
        if current.state in ("approved", "running"):
            current.state = "cancelled"
            current.lease_owner = None
            current.lease_expires_at = None
            current.decided_at = current.decided_at or _now()
            current.decided_by_user_id = current.user_id
            record_audit_log(db, organization_id=organization_id, user_id=current.user_id,
                             action="chat.research_cancelled", resource_type="conversation_research_request",
                             resource_id=current.id, new_value={"state": "cancelled", "reason": "consent_revoked"})
            db.commit()
            db.refresh(current)
        return current
    except _ResearchRetryLater as exc:
        db.rollback()
        current = db.execute(select(ConversationResearchRequest).where(
            ConversationResearchRequest.id == request_id,
            ConversationResearchRequest.organization_id == organization_id,
        ).with_for_update()).scalar_one_or_none()
        if current is None:
            return None
        if current.state == "running" and current.lease_owner == lease_owner:
            # Keep a short cooldown lease so another queued copy cannot immediately race this retry.
            current.lease_expires_at = _now() + timedelta(seconds=DISPATCH_RETRY_SECONDS)
            record_audit_log(
                db, organization_id=organization_id, user_id=current.user_id,
                action="chat.research_waiting", resource_type="conversation_research_request",
                resource_id=current.id,
                new_value={"state": "running", "reason": exc.reason, "retry_after_seconds": DISPATCH_RETRY_SECONDS},
            )
            db.commit()
            db.refresh(current)
        return current


def _run_active(db: Session, req: ConversationResearchRequest, actor_user_id: UUID, provider,
                check_write_allowed: Callable[[], None], lease_owner: UUID) -> ConversationResearchRequest:  # noqa: ANN001
    def check_claimed() -> None:
        check_write_allowed()
        db.refresh(req)
        if req.state != "running" or req.lease_owner != lease_owner:
            raise _ResearchLeaseLost

    # --- step 5: resume the existing project/task or create the first attempt ----------------
    try:
        check_claimed()
        project = None
        if req.research_project_id is not None:
            project = db.execute(select(ResearchProject).where(
                ResearchProject.id == req.research_project_id,
                ResearchProject.organization_id == req.organization_id,
            )).scalar_one_or_none()
            if project is None:
                raise RuntimeError("The linked research project is missing or belongs to another organization.")
        if project is None:
            project = research_project_service.create_research_project(
                db, organization_id=req.organization_id,
                name=_project_name(req),
                objective=_objective(req),
                mode=ResearchMode.GAP_DRIVEN if req.knowledge_gap_id else ResearchMode.USER_DRIVEN,
                knowledge_gap_id=req.knowledge_gap_id, actor_user_id=actor_user_id, commit=False,
                owner_user_id=req.user_id,
            )
            req.research_project_id = project.id
            db.commit()
            db.refresh(req)
            db.refresh(project)

        check_claimed()
        if project.status != ResearchProjectStatus.ACTIVE:
            research_project_service.transition_research_project(
                db, project=project, new_status=ResearchProjectStatus.ACTIVE, actor_user_id=actor_user_id,
            )

        check_claimed()
        task = db.execute(
            select(ResearchTask)
            .where(
                ResearchTask.organization_id == req.organization_id,
                ResearchTask.origin_chat_request_id == req.id,
                ResearchTask.research_project_id == project.id,
            )
            .order_by(ResearchTask.created_at.desc(), ResearchTask.id.desc())
            .limit(1)
            .with_for_update()
        ).scalar_one_or_none()

        if task is not None and task.status == ResearchTaskStatus.RUNNING:
            # The provider may have completed remotely, but no durable result exists; record that
            # uncertainty and create a fresh, auditable attempt.
            research_task_service.fail_interrupted_chat_task(
                db, task_id=task.id, organization_id=req.organization_id,
            )
            task = None

        if task is None:
            check_claimed()
            task = research_task_service.create_research_task(
                db, organization_id=req.organization_id, research_project_id=project.id,
                task_type=TASK_TYPE, query=req.question, actor_user_id=actor_user_id,
                origin_chat_request_id=req.id,
            )

        if task.status == ResearchTaskStatus.PENDING:
            check_claimed()
            task = research_task_service.queue_research_task(db, task=task, actor_user_id=actor_user_id)

        if task.status == ResearchTaskStatus.QUEUED:
            check_claimed()
            task = research_task_service.execute_research_task(
                db, task_id=task.id, organization_id=req.organization_id,
                actor_user_id=actor_user_id, provider=provider, check_write_allowed=check_claimed,
            )
    except (_ResearchLeaseLost, _OnlineResearchRevoked, _ConversationDeleted):
        raise
    except Exception as exc:                       # noqa: BLE001 - record a durable reason for real failures
        logger.warning("chat research %s could not be executed (%s)", req.id, type(exc).__name__)
        db.rollback()
        check_claimed()
        db.refresh(req)
        return _fail(db, req, f"Research could not be resumed: {type(exc).__name__}", lease_owner=lease_owner)

    check_claimed()
    if task.status != ResearchTaskStatus.COMPLETED:
        reason = (task.result or {}).get("summary") or f"The research task ended {task.status.value}."
        return _fail(db, req, reason, lease_owner=lease_owner)

    # --- step 6: register what it found -------------------------------------------------------
    req.sources_added = _source_count(db, task)
    db.commit()
    db.refresh(req)

    # --- step 7 & 8: reconcile and re-answer only if the knowledge actually changed ------------
    if req.sources_added == 0:
        check_claimed()
        return _complete(db, req, lease_owner=lease_owner, sources_added=0)

    convo = db.execute(select(Conversation).where(
        Conversation.id == req.conversation_id,
        Conversation.organization_id == req.organization_id,
        Conversation.user_id == req.user_id,
    )).scalar_one_or_none()
    user = db.execute(select(User).where(
        User.id == req.user_id, User.organization_id == req.organization_id,
    )).scalar_one_or_none()
    if convo is None or user is None:
        return _fail(db, req, "The conversation this request belongs to no longer exists.", lease_owner=lease_owner)

    try:
        check_claimed()
        # The stable key makes a crash after the answer write idempotent. If the question turn exists
        # without an answer, resume its stored AIJob and original grounding context.
        client_request_id = f"chat-reanswer-{req.id}"
        user_turn = db.execute(select(ConversationMessage).where(
            ConversationMessage.conversation_id == convo.id,
            ConversationMessage.client_request_id == client_request_id,
        )).scalar_one_or_none()
        if user_turn is not None:
            answer = db.execute(select(ConversationMessage).where(
                ConversationMessage.conversation_id == convo.id,
                ConversationMessage.answers_message_id == user_turn.id,
            ).order_by(ConversationMessage.position.asc()).limit(1)).scalar_one_or_none()
            if answer is None:
                answer = chat_service.resume_unanswered(
                    db, convo=convo, user=user, message=user_turn,
                )
        else:
            answer = chat_service.ask(
                db, convo=convo, user=user, question=req.question,
                client_request_id=client_request_id, allow_online_research=False,
            )
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = detail.get("code")
        if exc.status_code == 409 and code in {
            "request_in_progress", "LEASED_BY_ANOTHER_WORKER", "LEASE_LOST",
        }:
            raise _ResearchRetryLater(str(code)) from exc
        db.rollback()
        check_claimed()
        db.refresh(req)
        logger.warning("chat research %s: re-answer failed (%s)", req.id, type(exc).__name__)
        return _fail(db, req, f"Research added {req.sources_added} source(s), but the question could not be answered again.", lease_owner=lease_owner)
    except (_ResearchLeaseLost, _OnlineResearchRevoked, _ConversationDeleted):
        raise
    except Exception as exc:                       # noqa: BLE001
        db.rollback()
        check_claimed()
        db.refresh(req)
        logger.warning("chat research %s: re-answer failed (%s)", req.id, type(exc).__name__)
        return _fail(db, req, f"Research added {req.sources_added} source(s), but the question could not be answered again.", lease_owner=lease_owner)

    check_claimed()
    saved_as_knowledge = False
    if chat_service.can_save_chat_knowledge(answer):
        cited_source_exists = select(ConversationCitation.id).join(Source, (
            (Source.id == ConversationCitation.source_id)
            & (Source.organization_id == req.organization_id)
            & Source.archived_at.is_(None)
        )).where(
            ConversationCitation.message_id == answer.id,
            ConversationCitation.organization_id == req.organization_id,
        ).exists()
        if db.scalar(select(cited_source_exists)):
            chat_service.save_chat_knowledge(db, message=answer, user=user)
            saved_as_knowledge = True

    return _complete(
        db, req, lease_owner=lease_owner, sources_added=req.sources_added,
        reanswer_message_id=answer.id, answer_state=answer.answer_state,
        saved_as_knowledge=saved_as_knowledge,
    )


def run_by_id(db: Session, *, request_id: UUID, organization_id: UUID,
              provider=None) -> ConversationResearchRequest | None:  # noqa: ANN001
    """Entry point for the worker, which has an id and a tenant and nothing else."""
    req = db.execute(
        select(ConversationResearchRequest).where(
            ConversationResearchRequest.id == request_id,
            ConversationResearchRequest.organization_id == organization_id)
    ).scalar_one_or_none()
    if req is None:
        logger.warning("chat research %s not found for organization %s", request_id, organization_id)
        return None
    return run(db, req=req, provider=provider)

