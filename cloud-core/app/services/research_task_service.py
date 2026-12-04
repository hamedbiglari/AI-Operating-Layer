"""
ResearchTask service.

Tenant isolation is the two-hop pattern established for Document
(source_id) and Evidence (source_id/document_id) in earlier phases:
`research_project_id` must belong to the caller's org (via
research_project_service.get_research_project_or_404) before a Task can
be created under it — "a task must never be able to escape the
organization of its ResearchProject" (master spec section 7), enforced
here at the service layer AND, structurally, via the FK itself only
ever pointing at a real project row.

`execute_research_task` is the "worker execution foundation" (section
17): it runs the configured ResearchProvider, maps its
ResearchOutcomeStatus onto ResearchTaskStatus, persists any references
it reported (each resolved and tenant-checked exactly like
research_task_service._resolve_reference does for CREATE), and leaves a
clear audit trail (started / completed / failed). The provider is asked
for by `get_research_provider(db=..., organization_id=..., task=...)`:
a discovery provider's output is new rows, so it is handed the context
of this execution to bind rather than being a context-free singleton. It is deliberately
plain, synchronous, DB-agnostic-of-caller code — app/workers/
research_tasks.py wraps it in a Celery task; nothing here assumes it is
called from a worker versus called directly (same "the function doesn't
assume synchronous execution" principle Phase 3 established for
document_chunk_service.process_document).
"""

from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, null, select, update
from sqlalchemy.orm import Session

from app.schemas.common import SortDirection, SortParams, apply_sort

from app.integrations.research.base import ResearchOutcomeStatus, ResearchProvider
from app.integrations.research.base import get_research_provider as _default_get_research_provider
from app.models.claim import Claim
from app.models.conversation import ConversationResearchRequest
from app.models.document import Document
from app.models.enums import ResearchReferenceRole, ResearchReferenceType, ResearchTaskStatus
from app.models.evidence import Evidence
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.research_task import ResearchTask
from app.models.research_project import ResearchProject
from app.models.research_task_reference import ResearchTaskReference
from app.models.research_federation import ResearchHit, ResearchProviderRun, ResearchQuery
from app.models.source import Source
from app.security.chat_ownership import no_other_chat_owner_clause, readable_research_project_clause
from app.security.tenant import get_tenant_scoped_or_404
from app.services.audit import record_audit_log
from app.services.research_project_service import get_research_project_or_404


class InvalidResearchTaskTransitionError(Exception):
    """Raised when a requested status transition is not in
    _VALID_TRANSITIONS for the task's current status."""


class ResearchTaskNotEditableError(Exception):
    """Raised when a plain field edit is attempted on a task that is no
    longer PENDING (see ResearchTaskUpdate's docstring)."""


# The literal lifecycle master spec section 17 describes, plus one
# escape hatch (CANCELLED) — see ResearchTaskStatus's docstring.
_VALID_TRANSITIONS: dict[ResearchTaskStatus, frozenset[ResearchTaskStatus]] = {
    ResearchTaskStatus.PENDING: frozenset({ResearchTaskStatus.QUEUED, ResearchTaskStatus.CANCELLED}),
    ResearchTaskStatus.QUEUED: frozenset({ResearchTaskStatus.RUNNING, ResearchTaskStatus.CANCELLED}),
    ResearchTaskStatus.RUNNING: frozenset(
        {ResearchTaskStatus.COMPLETED, ResearchTaskStatus.FAILED, ResearchTaskStatus.CANCELLED}
    ),
    ResearchTaskStatus.COMPLETED: frozenset(),
    ResearchTaskStatus.FAILED: frozenset(),
    ResearchTaskStatus.CANCELLED: frozenset(),
}

# Polymorphic resolver for ResearchTaskReference.reference_id, the same
# technique relationship_service.py's _NODE_TYPE_TO_MODEL uses for
# Relationship's subject/object.
_REFERENCE_TYPE_TO_MODEL = {
    ResearchReferenceType.SOURCE: Source,
    ResearchReferenceType.DOCUMENT: Document,
    ResearchReferenceType.EVIDENCE: Evidence,
    ResearchReferenceType.CLAIM: Claim,
    ResearchReferenceType.KNOWLEDGE_OBJECT: KnowledgeObject,
    ResearchReferenceType.KNOWLEDGE_GAP: KnowledgeGap,
}

_OUTCOME_TO_TASK_STATUS = {
    ResearchOutcomeStatus.RESULT_FOUND: ResearchTaskStatus.COMPLETED,
    ResearchOutcomeStatus.NOT_CONFIGURED: ResearchTaskStatus.FAILED,
    ResearchOutcomeStatus.PROVIDER_FAILED: ResearchTaskStatus.FAILED,
    ResearchOutcomeStatus.NO_RESULT_FOUND: ResearchTaskStatus.FAILED,
    ResearchOutcomeStatus.RESULT_INACCESSIBLE: ResearchTaskStatus.FAILED,
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _resolve_reference(db: Session, *, reference_type: ResearchReferenceType, reference_id: UUID, organization_id: UUID) -> None:
    model = _REFERENCE_TYPE_TO_MODEL[reference_type]
    get_tenant_scoped_or_404(
        db, model, reference_id, organization_id=organization_id,
        not_found_message=f"{reference_type.value} not found",
    )


def list_research_tasks(
    db: Session,
    *,
    organization_id: UUID,
    research_project_id: UUID | None,
    user_id: UUID | None = None,
    status: ResearchTaskStatus | None,
    sort: SortParams | None = None,
    limit: int,
    offset: int,
) -> tuple[list[ResearchTask], int]:
    base = select(ResearchTask).where(ResearchTask.organization_id == organization_id)
    if user_id is not None:
        from sqlalchemy import exists
        base = base.where(exists(select(1).where(
            ResearchProject.id == ResearchTask.research_project_id,
            ResearchProject.organization_id == ResearchTask.organization_id,
            readable_research_project_clause(user_id),
        )))
        base = base.where(no_other_chat_owner_clause(
            organization_column=ResearchTask.organization_id,
            related_column=ResearchTask.research_project_id,
            link_column=ConversationResearchRequest.research_project_id,
            user_id=user_id,
        ))
    if research_project_id:
        base = base.where(ResearchTask.research_project_id == research_project_id)
    if status:
        base = base.where(ResearchTask.status == status)

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, ResearchTask, sort, "created_at", SortDirection.DESC).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return list(rows), total


def get_research_task_or_404(db: Session, *, task_id: UUID, organization_id: UUID) -> ResearchTask:
    return get_tenant_scoped_or_404(
        db, ResearchTask, task_id, organization_id=organization_id, not_found_message="Research task not found"
    )


def create_research_task(
    db: Session,
    *,
    organization_id: UUID,
    research_project_id: UUID,
    task_type: str,
    query: str,
    actor_user_id: UUID,
    commit: bool = True,
    origin_chat_request_id: UUID | None = None,
) -> ResearchTask:
    # Raises 404 if the project doesn't exist or belongs to another
    # organization — this IS the tenant-isolation check for task
    # creation (mirrors entity_service.create_entity's own comment).
    project = get_research_project_or_404(db, project_id=research_project_id, organization_id=organization_id)
    if project.privacy_state == "quarantined" or (project.privacy_state == "private" and project.owner_user_id != actor_user_id):
        raise HTTPException(404, "Research project not found")

    task = ResearchTask(
        organization_id=organization_id,
        research_project_id=research_project_id,
        task_type=task_type,
        query=query,
        origin_chat_request_id=origin_chat_request_id,
        status=ResearchTaskStatus.PENDING,
    )
    db.add(task)
    db.flush()

    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="research_task.created",
        resource_type="research_task",
        resource_id=task.id,
        new_value={"task_type": task.task_type, "research_project_id": str(research_project_id)},
    )
    if commit:
        db.commit()
        db.refresh(task)
    return task


def update_research_task(
    db: Session,
    *,
    task: ResearchTask,
    task_type: str | None,
    query: str | None,
    actor_user_id: UUID,
) -> ResearchTask:
    db.refresh(task, with_for_update=True)
    if task.chat_deleted_at is not None or task.status != ResearchTaskStatus.PENDING:
        raise ResearchTaskNotEditableError(
            f"Cannot edit a research task once it is past PENDING (current status: '{task.status.value}')."
        )

    project = get_research_project_or_404(db, project_id=task.research_project_id, organization_id=task.organization_id)
    private = project.privacy_state == "private"
    old_value = {"task_type": task.task_type, "query": "[private]" if private else task.query}

    if task_type is not None:
        task.task_type = task_type
    if query is not None:
        task.query = query

    db.flush()
    record_audit_log(
        db,
        organization_id=task.organization_id,
        user_id=actor_user_id,
        action="research_task.updated",
        resource_type="research_task",
        resource_id=task.id,
        old_value=old_value,
        new_value={"task_type": task.task_type, "query": "[private]" if private else task.query},
    )
    db.commit()
    db.refresh(task)
    return task


def _transition(db: Session, *, task: ResearchTask, new_status: ResearchTaskStatus, actor_user_id: UUID | None, action: str) -> ResearchTask:
    with db.no_autoflush:
        old_status, chat_deleted_at = db.execute(select(ResearchTask.status, ResearchTask.chat_deleted_at).where(
            ResearchTask.id == task.id, ResearchTask.organization_id == task.organization_id,
        ).with_for_update()).one()
    allowed = _VALID_TRANSITIONS.get(old_status, frozenset())
    if chat_deleted_at is not None or new_status not in allowed:
        raise InvalidResearchTaskTransitionError(
            f"Cannot transition research task from '{old_status.value}' to '{new_status.value}'. "
            f"Valid transitions from '{task.status.value}': "
            f"{sorted(s.value for s in allowed) or 'none (terminal state)'}."
        )

    task.status = new_status

    db.flush()
    record_audit_log(
        db,
        organization_id=task.organization_id,
        user_id=actor_user_id,
        action=action,
        resource_type="research_task",
        resource_id=task.id,
        old_value={"status": old_status.value},
        new_value={"status": task.status.value},
    )
    db.commit()
    db.refresh(task)
    return task


def queue_research_task(db: Session, *, task: ResearchTask, actor_user_id: UUID) -> ResearchTask:
    """PENDING -> QUEUED. The API layer calls this, then dispatches
    app/workers/research_tasks.py::execute_research_task_job (a Celery
    task) — this function only records the state transition; it does
    NOT run the provider itself (see execute_research_task for that)."""
    return _transition(db, task=task, new_status=ResearchTaskStatus.QUEUED, actor_user_id=actor_user_id, action="research_task.queued")


def cancel_research_task(db: Session, *, task: ResearchTask, actor_user_id: UUID) -> ResearchTask:
    return _transition(db, task=task, new_status=ResearchTaskStatus.CANCELLED, actor_user_id=actor_user_id, action="research_task.cancelled")


def exclusive_conversation_projects(*, organization_id: UUID, user_id: UUID, conversation_id: UUID):
    """Select private project IDs dedicated to this conversation and owner."""
    request = ConversationResearchRequest
    linked_projects = select(request.research_project_id).where(
        request.organization_id == organization_id,
        request.user_id == user_id,
        request.conversation_id == conversation_id,
        request.research_project_id.is_not(None),
    )
    conflicting_link = select(request.id).where(
        request.research_project_id == ResearchProject.id,
        (request.organization_id != organization_id)
        | (request.user_id != user_id)
        | (request.conversation_id != conversation_id),
    ).correlate(ResearchProject).exists()
    return select(ResearchProject.id).where(
        ResearchProject.id.in_(linked_projects),
        ResearchProject.organization_id == organization_id,
        ResearchProject.owner_user_id == user_id,
        ResearchProject.privacy_state == "private",
        ~conflicting_link,
    )


def clean_conversation_tasks(db: Session, *, organization_id: UUID, user_id: UUID,
                             conversation_id: UUID) -> tuple[int, int]:
    """Cancel linked tasks and remove payloads with explicit chat provenance."""
    request = ConversationResearchRequest
    exclusive_projects = exclusive_conversation_projects(
        organization_id=organization_id, user_id=user_id, conversation_id=conversation_id,
    )
    cancelled_ids = db.execute(
        update(ResearchTask).where(
            ResearchTask.organization_id == organization_id,
            ResearchTask.research_project_id.in_(exclusive_projects),
            ResearchTask.status.in_((ResearchTaskStatus.PENDING, ResearchTaskStatus.QUEUED,
                                     ResearchTaskStatus.RUNNING)),
        ).values(status=ResearchTaskStatus.CANCELLED).returning(ResearchTask.id)
    ).scalars().all()
    origin_matches = select(request.id).where(
        request.id == ResearchTask.origin_chat_request_id,
        request.organization_id == organization_id,
        request.user_id == user_id,
        request.conversation_id == conversation_id,
        request.research_project_id == ResearchTask.research_project_id,
    ).correlate(ResearchTask).exists()
    purged_ids = db.execute(
        update(ResearchTask).where(
            ResearchTask.organization_id == organization_id,
            ResearchTask.research_project_id.in_(exclusive_projects),
            ResearchTask.chat_deleted_at.is_(None),
            origin_matches,
        ).values(query="", result=null(), chat_deleted_at=_utcnow()).returning(ResearchTask.id)
    ).scalars().all()
    if not purged_ids:
        return len(cancelled_ids), 0

    query_ids = select(ResearchQuery.id).where(
        ResearchQuery.organization_id == organization_id,
        ResearchQuery.research_task_id.in_(purged_ids),
    )
    provider_run_ids = select(ResearchProviderRun.id).where(
        ResearchProviderRun.organization_id == organization_id,
        ResearchProviderRun.research_query_id.in_(query_ids),
    )
    db.execute(delete(ResearchHit).where(
        ResearchHit.organization_id == organization_id, ResearchHit.provider_run_id.in_(provider_run_ids),
    ))
    db.execute(delete(ResearchTaskReference).where(
        ResearchTaskReference.organization_id == organization_id,
        ResearchTaskReference.research_task_id.in_(purged_ids),
    ))
    db.execute(update(ResearchQuery).where(
        ResearchQuery.organization_id == organization_id, ResearchQuery.research_task_id.in_(purged_ids),
    ).values(query_text="", keyword_ids=null()))
    return len(cancelled_ids), len(purged_ids)


def list_task_references(
    db: Session, *, task_id: UUID, organization_id: UUID, limit: int, offset: int, sort: SortParams | None = None
) -> tuple[list[ResearchTaskReference], int]:
    get_research_task_or_404(db, task_id=task_id, organization_id=organization_id)
    base = select(ResearchTaskReference).where(
        ResearchTaskReference.research_task_id == task_id,
        ResearchTaskReference.organization_id == organization_id,
    )
    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, ResearchTaskReference, sort, "created_at", SortDirection.ASC).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return list(rows), total


def fail_interrupted_chat_task(
    db: Session,
    *,
    task_id: UUID,
    organization_id: UUID,
) -> ResearchTask:
    """Close a chat research attempt whose worker lease expired without a durable outcome.

    The provider may have completed remotely before the worker died, so the recorded result is
    explicitly unknown. Chat recovery starts a new task attempt instead of treating this as success.
    """
    task = get_research_task_or_404(db, task_id=task_id, organization_id=organization_id)
    db.refresh(task, with_for_update=True)
    if task.origin_chat_request_id is None:
        raise ValueError("Only a chat-linked research task can be marked interrupted here.")
    if task.status != ResearchTaskStatus.RUNNING:
        return task

    task.result = {
        "outcome_status": "interrupted",
        "summary": "The worker stopped before a durable result was recorded; provider outcome is unknown.",
        "outcome_unknown": True,
    }
    task.completed_at = _utcnow()
    return _transition(
        db, task=task, new_status=ResearchTaskStatus.FAILED, actor_user_id=None,
        action="research_task.worker_interrupted",
    )


def execute_research_task(
    db: Session,
    *,
    task_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID | None,
    provider: ResearchProvider | None = None,
    check_write_allowed: Callable[[], None] | None = None,
) -> ResearchTask:
    """Run the configured ResearchProvider for one task and persist the
    outcome. Callable directly (used by the tests below) or via the
    Celery wrapper in app/workers/research_tasks.py — this function
    itself has no dependency on Celery.

    Only PENDING or QUEUED tasks can be executed (RUNNING/terminal
    tasks raise InvalidResearchTaskTransitionError via the same
    transition table every other status change goes through, so a task
    can never be "executed" twice concurrently by two racing callers
    without at least one of them failing the transition check first).

    Section 12's boundary is enforced by NOT enforcing anything here:
    this function only ever writes to `research_tasks` and
    `research_task_references`. It never creates, updates, or reviews a
    Claim or Evidence row itself — a real provider that discovers new
    evidence would call evidence_service.create_evidence directly
    (which defaults status=DRAFT, human_reviewed=False, exactly the
    "discovery is not verification" guarantee section 12 requires), not
    have this function do it on its provider's behalf.
    """
    task = get_tenant_scoped_or_404(
        db, ResearchTask, task_id, organization_id=organization_id, not_found_message="Research task not found"
    )

    # Workers may execute assigned private work, but must validate its durable
    # provenance before committing any lifecycle change or invoking a provider.
    from app.security.chat_ownership import require_chat_project_owner
    project = get_research_project_or_404(db, project_id=task.research_project_id,
                                        organization_id=organization_id)
    require_chat_project_owner(db, organization_id=organization_id, project_id=project.id,
                               user_id=actor_user_id if actor_user_id is not None else project.owner_user_id)
    if check_write_allowed is not None:
        check_write_allowed()
    task.started_at = _utcnow()
    task = _transition(
        db, task=task, new_status=ResearchTaskStatus.RUNNING, actor_user_id=actor_user_id,
        action="research_task.started",
    )

    active_provider = provider or _default_get_research_provider(
        db=db, organization_id=organization_id, task=task)
    outcome = active_provider.run(task_type=task.task_type, query=task.query)

    if check_write_allowed is not None:
        check_write_allowed()
    db.refresh(task, with_for_update=True)
    if task.chat_deleted_at is not None or task.status == ResearchTaskStatus.CANCELLED:
        db.rollback()
        return task
    for ref in outcome.references:
        ref_type = ResearchReferenceType(ref.reference_type)
        ref_role = ResearchReferenceRole(ref.role)
        _resolve_reference(db, reference_type=ref_type, reference_id=UUID(ref.reference_id), organization_id=organization_id)
        db.add(
            ResearchTaskReference(
                organization_id=organization_id,
                research_task_id=task.id,
                reference_type=ref_type,
                reference_id=UUID(ref.reference_id),
                role=ref_role,
            )
        )
    if outcome.references:
        db.flush()

    final_status = _OUTCOME_TO_TASK_STATUS[outcome.status]
    task.result = {
        "outcome_status": outcome.status.value,
        "summary": outcome.summary,
        "raw": outcome.raw,
        "reference_count": len(outcome.references),
    }
    task.completed_at = _utcnow()

    task = _transition(
        db, task=task, new_status=final_status, actor_user_id=actor_user_id,
        action="research_task.completed" if final_status == ResearchTaskStatus.COMPLETED else "research_task.failed",
    )
    # result/completed_at were set on `task` above, before this call —
    # _transition's own db.flush()/db.commit() picks up every pending
    # attribute change on the session, not just the status assignment
    # it makes itself, so no separate write is needed for them here.
    return task
