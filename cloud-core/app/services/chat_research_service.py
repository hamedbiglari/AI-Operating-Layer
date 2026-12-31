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
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation, ConversationCitation, ConversationResearchRequest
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


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fail(db: Session, req: ConversationResearchRequest, reason: str) -> ConversationResearchRequest:
    """A failure always carries its reason — the schema refuses `failed` with a null `error`."""
    req.state = "failed"
    req.error = reason
    record_audit_log(db, organization_id=req.organization_id, user_id=req.user_id,
                     action="chat.research_failed", resource_type="conversation_research_request",
                     resource_id=req.id, new_value={"state": req.state, "error": "[private]"})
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


def run(db: Session, *, req: ConversationResearchRequest, actor: User | None = None,
        provider=None) -> ConversationResearchRequest | None:  # noqa: ANN001
    """Carry out one approved request. Safe to call once; a request already past `approved` is left
    alone rather than run twice."""
    if req.state != "approved":
        logger.info("chat research %s is %s, not approved — nothing to run", req.id, req.state)
        return req

    actor_user_id = actor.id if actor is not None else req.user_id
    conversation_id, organization_id, request_id = req.conversation_id, req.organization_id, req.id

    def check_write_allowed() -> None:
        existing = db.execute(
            select(Conversation.id).where(
                Conversation.id == conversation_id,
                Conversation.user_id == req.user_id,
                Conversation.organization_id == organization_id,
            ).with_for_update()
        ).scalar_one_or_none()
        if existing is None:
            raise _ConversationDeleted
        state = db.scalar(select(ConversationResearchRequest.state).where(
            ConversationResearchRequest.id == request_id,
            ConversationResearchRequest.organization_id == organization_id,
        ).with_for_update())
        if state not in ("approved", "running"):
            raise _RequestStopped
        settings = chat_service.get_settings(db, organization_id)
        if (settings is None or settings.online_research == "disabled"
                or (req.authorization_basis == "preauthorized" and settings.online_research != "preauthorized")
                or not chat_service.online_search_enabled(db, req.user_id)):
            raise _OnlineResearchRevoked

    try:
        return _run_active(db, req, actor_user_id, provider, check_write_allowed)
    except _RequestStopped:
        db.rollback()
        return None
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
            current.decided_at = current.decided_at or _now()
            current.decided_by_user_id = current.user_id
            record_audit_log(db, organization_id=organization_id, user_id=current.user_id,
                             action="chat.research_cancelled", resource_type="conversation_research_request",
                             resource_id=current.id, new_value={"state": "cancelled", "reason": "consent_revoked"})
            db.commit()
            db.refresh(current)
        return current


def _run_active(db: Session, req: ConversationResearchRequest, actor_user_id: UUID, provider,
                check_write_allowed: Callable[[], None]) -> ConversationResearchRequest:  # noqa: ANN001
    check_write_allowed()
    db.refresh(req)
    if req.state != "approved":
        db.rollback()
        return req
    req.state = "running"
    db.commit()

    # --- step 5: perform, through the one research engine this project has -------------------
    try:
        check_write_allowed()
        project = research_project_service.create_research_project(
            db, organization_id=req.organization_id,
            name=_project_name(req),
            objective=_objective(req),
            # `gap_driven` is only honest when a gap was actually recorded — the schema refuses it
            # otherwise. A question with no topic pinned produced no gap row, and the reason the
            # investigation exists is then the user's own question.
            mode=ResearchMode.GAP_DRIVEN if req.knowledge_gap_id else ResearchMode.USER_DRIVEN,
            knowledge_gap_id=req.knowledge_gap_id, actor_user_id=actor_user_id, commit=False,
            owner_user_id=req.user_id)
        req.research_project_id = project.id
        db.commit()

        check_write_allowed()
        research_project_service.transition_research_project(
            db, project=project, new_status=ResearchProjectStatus.ACTIVE, actor_user_id=actor_user_id)

        check_write_allowed()
        task = research_task_service.create_research_task(
            db, organization_id=req.organization_id, research_project_id=project.id,
            task_type=TASK_TYPE, query=req.question, actor_user_id=actor_user_id,
            origin_chat_request_id=req.id)

        # The task lifecycle is pending -> queued -> running; execution refuses to start from
        # pending, which is what stops two callers racing the same task into RUNNING.
        check_write_allowed()
        task = research_task_service.queue_research_task(db, task=task, actor_user_id=actor_user_id)

        task = research_task_service.execute_research_task(
            db, task_id=task.id, organization_id=req.organization_id,
            actor_user_id=actor_user_id, provider=provider, check_write_allowed=check_write_allowed)
    except (_ConversationDeleted, _RequestStopped):
        raise
    except Exception as exc:                       # noqa: BLE001 - the reason is reported, not swallowed
        logger.warning("chat research %s could not be executed (%s)", req.id, type(exc).__name__)
        # An error before the project/provenance commit must not be followed by
        # _fail's commit, which would publish an unlinked private project.
        db.rollback()
        check_write_allowed()
        db.refresh(req)
        return _fail(db, req, f"Research could not be started: {exc}")

    check_write_allowed()
    if task.status != ResearchTaskStatus.COMPLETED:
        # The commonest case in a deployment with no provider configured. The research layer already
        # recorded exactly why; it is repeated here so the chat user sees it without a second lookup.
        reason = (task.result or {}).get("summary") or f"The research task ended {task.status.value}."
        return _fail(db, req, reason)

    # --- step 6: register what it found -------------------------------------------------------
    req.sources_added = _source_count(db, task)
    db.commit()

    # --- step 7 & 8: reconcile, and re-answer only if the knowledge actually changed -----------
    if req.sources_added == 0:
        check_write_allowed()
        req.state = "completed"
        record_audit_log(db, organization_id=req.organization_id, user_id=req.user_id,
                         action="chat.research_completed", resource_type="conversation_research_request",
                         resource_id=req.id,
                         new_value={"state": req.state, "sources_added": 0, "reanswered": False})
        db.commit()
        db.refresh(req)
        return req

    convo = db.get(Conversation, req.conversation_id)
    user = db.get(User, req.user_id)
    if convo is None or user is None:
        return _fail(db, req, "The conversation this request belongs to no longer exists.")

    try:
        # A completed research request gets one re-answer pass. If its evidence is still insufficient,
        # report that outcome instead of recursively queuing another web search from the worker.
        answer = chat_service.ask(db, convo=convo, user=user, question=req.question,
                                  allow_online_research=False)
    except Exception as exc:                       # noqa: BLE001
        db.rollback()
        check_write_allowed()
        logger.warning("chat research %s: re-answer failed (%s)", req.id, type(exc).__name__)
        # The research itself succeeded; only the re-answer did not. Both facts are recorded.
        return _fail(db, req, f"Research added {req.sources_added} source(s), but the question could "
                              f"not be answered again: {exc}")

    check_write_allowed()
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
    req.reanswer_message_id = answer.id
    req.state = "completed"
    record_audit_log(db, organization_id=req.organization_id, user_id=req.user_id,
                     action="chat.research_completed", resource_type="conversation_research_request",
                     resource_id=req.id,
                     new_value={"state": req.state, "sources_added": req.sources_added,
                                "reanswered": True, "answer_state": answer.answer_state,
                                "saved_as_knowledge": saved_as_knowledge})
    db.commit()
    db.refresh(req)
    return req


class _RequestStopped(Exception):
    pass


def recover_requests(db: Session) -> list[tuple[UUID, UUID]]:
    """Retry lost dispatches. Never replay a running request with uncertain provider effects."""
    now = _now()
    request = ConversationResearchRequest
    rows = db.scalars(select(request).join(Conversation, (
        (Conversation.id == request.conversation_id)
        & (Conversation.organization_id == request.organization_id)
        & (Conversation.user_id == request.user_id)
    )).where(
        request.authorization_basis.in_(("user_approved", "preauthorized")),
        ((request.state == "approved") & (request.updated_at < now - timedelta(minutes=5)))
        | ((request.state == "running") & (request.updated_at < now - timedelta(hours=2))),
    ).order_by(request.updated_at, request.id).limit(50).with_for_update(skip_locked=True)
      .execution_options(populate_existing=True)).all()
    pending = []
    for row in rows:
        if row.state == "approved" and row.research_project_id is None:
            row.updated_at = now
            pending.append((row.id, row.organization_id))
        else:
            row.state = "failed"
            row.error = "Research interrupted. Check existing results before starting another search."
            record_audit_log(db, organization_id=row.organization_id, user_id=row.user_id,
                             action="chat.research_failed", resource_type="conversation_research_request",
                             resource_id=row.id, new_value={"state": "failed", "reason": "interrupted"})
    db.commit()
    return pending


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

