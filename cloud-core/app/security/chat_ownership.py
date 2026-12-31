"""Authorization helpers for private chat-derived AI jobs and memory."""
from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.sql.elements import ColumnElement

from app.models.ai_center import AIJob, AIWorkingMemory
from app.models.ai_execution import AIExecution
from app.models.conversation import ConversationResearchRequest
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.research_project import ResearchProject
from app.models.research_federation import ResearchQuestion
from app.models.research_planning import EvidenceCompletionTask


def require_chat_job_owner(job: AIJob, user_id: UUID) -> None:
    """Chat stage is server provenance; job keys alone are not an authorization signal."""
    if job.stage == "chat" and job.created_by_user_id != user_id:
        raise HTTPException(status_code=404, detail="AI job not found")


def readable_memory_clause(user_id: UUID) -> ColumnElement[bool]:
    """Keep shared memory visible while restricting chat-stage records to their job owner.

    A chat-stage memory row with no corresponding chat job is denied to everyone. This
    fails closed for orphaned/private rows without hiding ordinary organization memory.
    """
    matching_chat_job = exists(select(1).where(
        AIJob.organization_id == AIWorkingMemory.organization_id,
        AIJob.job_key == AIWorkingMemory.job_key,
        AIJob.stage == "chat",
    ))
    owned_chat_job = exists(select(1).where(
        AIJob.organization_id == AIWorkingMemory.organization_id,
        AIJob.job_key == AIWorkingMemory.job_key,
        AIJob.stage == "chat",
        AIJob.created_by_user_id == user_id,
    ))
    return or_(
        and_(~matching_chat_job, AIWorkingMemory.stage.is_distinct_from("chat")),
        owned_chat_job,
    )


def require_memory_job_owner(
    db, *, organization_id: UUID, job_key: str, user_id: UUID, memory_stage: str | None = None
) -> None:
    """Authorize a job-key based memory operation and conceal cross-owner existence."""
    job = db.execute(select(AIJob).where(
        AIJob.organization_id == organization_id,
        AIJob.job_key == job_key,
    )).scalar_one_or_none()
    if job is not None:
        require_chat_job_owner(job, user_id)
        if memory_stage == "chat" and job.stage != "chat":
            raise HTTPException(status_code=404, detail="AI memory not found")
    else:
        # Memory rows tagged as chat are private even if their parent job is missing.
        chat_memory = db.execute(select(AIWorkingMemory.id).where(
            AIWorkingMemory.organization_id == organization_id,
            AIWorkingMemory.job_key == job_key,
            AIWorkingMemory.stage == "chat",
        ).limit(1)).first()
        if chat_memory is not None:
            raise HTTPException(status_code=404, detail="AI memory not found")


def readable_execution_clause(user_id: UUID) -> ColumnElement[bool]:
    """Hide chat execution telemetry with the same provenance rule as its job."""
    matching_chat_job = exists(select(1).where(
        AIJob.id == AIExecution.ai_job_id,
        AIJob.organization_id == AIExecution.organization_id,
        AIJob.stage == "chat",
    ))
    owned_chat_job = exists(select(1).where(
        AIJob.id == AIExecution.ai_job_id,
        AIJob.organization_id == AIExecution.organization_id,
        AIJob.stage == "chat",
        AIJob.created_by_user_id == user_id,
    ))
    return or_(
        and_(~matching_chat_job, AIExecution.stage.is_distinct_from("chat")),
        owned_chat_job,
    )


def no_other_chat_owner_clause(
    *, organization_column, related_column, link_column, user_id: UUID
) -> ColumnElement[bool]:
    """Permit unlinked/shared rows and linked chat records only to their single owner."""
    return ~exists(select(1).where(
        link_column == related_column,
        or_(ConversationResearchRequest.organization_id != organization_column,
            ConversationResearchRequest.user_id != user_id),
    ))


def readable_knowledge_gap_clause(user_id: UUID) -> ColumnElement[bool]:
    """Keep explicitly shared organization gaps readable; conflict gaps stay with their knowledge owner."""
    conflict_gap_owned = or_(
        KnowledgeGap.source_evidence_conflict_id.is_(None),
        exists(select(1).where(
            KnowledgeObject.id == KnowledgeGap.knowledge_object_id,
            KnowledgeObject.organization_id == KnowledgeGap.organization_id,
            KnowledgeObject.owner_user_id == user_id,
        )),
    )
    return and_(
        or_(
            KnowledgeGap.privacy_state == "shared",
            and_(KnowledgeGap.privacy_state == "private", KnowledgeGap.owner_user_id == user_id),
        ),
        conflict_gap_owned,
        no_other_chat_owner_clause(
            organization_column=KnowledgeGap.organization_id,
            related_column=KnowledgeGap.id,
            link_column=ConversationResearchRequest.knowledge_gap_id,
            user_id=user_id,
        ),
    )


def readable_research_project_clause(user_id: UUID) -> ColumnElement[bool]:
    return and_(
        or_(ResearchProject.privacy_state == "shared",
            and_(ResearchProject.privacy_state == "private", ResearchProject.owner_user_id == user_id)),
        or_(ResearchProject.knowledge_gap_id.is_(None), exists(select(1).where(
            KnowledgeGap.id == ResearchProject.knowledge_gap_id,
            KnowledgeGap.organization_id == ResearchProject.organization_id,
            or_(shared_knowledge_gap_clause(), and_(
                ResearchProject.privacy_state == "private",
                KnowledgeGap.privacy_state == "private",
                KnowledgeGap.owner_user_id == ResearchProject.owner_user_id,
                readable_knowledge_gap_clause(user_id),
            )),
        ))),
        ~exists(select(1).where(
            ConversationResearchRequest.research_project_id == ResearchProject.id,
            or_(ConversationResearchRequest.organization_id != ResearchProject.organization_id,
                ResearchProject.privacy_state != "private",
                ConversationResearchRequest.user_id.is_distinct_from(ResearchProject.owner_user_id)),
        )),
        no_other_chat_owner_clause(
            organization_column=ResearchProject.organization_id,
            related_column=ResearchProject.id,
            link_column=ConversationResearchRequest.research_project_id,
            user_id=user_id,
        ),
    )


def readable_research_question_clause(user_id: UUID) -> ColumnElement[bool]:
    project_ok = exists(select(1).where(
        ResearchProject.id == ResearchQuestion.research_project_id,
        ResearchProject.organization_id == ResearchQuestion.organization_id,
        readable_research_project_clause(user_id),
    ))
    return or_(
        and_(ResearchQuestion.privacy_state == "shared",
             or_(ResearchQuestion.research_project_id.is_(None), project_ok),
             ~exists(select(1).where(
                 ResearchProject.id == ResearchQuestion.research_project_id,
                 ResearchProject.privacy_state != "shared",
             ))),
        and_(ResearchQuestion.privacy_state == "private", ResearchQuestion.owner_user_id == user_id,
             or_(ResearchQuestion.research_project_id.is_(None), and_(project_ok,
                 exists(select(1).where(
                     ResearchProject.id == ResearchQuestion.research_project_id,
                     ResearchProject.privacy_state == "private",
                     ResearchProject.owner_user_id == ResearchQuestion.owner_user_id,
                 ))))),
    )


def readable_completion_task_clause(user_id: UUID) -> ColumnElement[bool]:
    """A planning task keeps its owner after either parent FK is removed."""
    task_private = and_(EvidenceCompletionTask.privacy_state == "private",
                        EvidenceCompletionTask.owner_user_id == user_id)
    gap_ok = or_(EvidenceCompletionTask.knowledge_gap_id.is_(None), exists(select(1).where(
        KnowledgeGap.id == EvidenceCompletionTask.knowledge_gap_id,
        KnowledgeGap.organization_id == EvidenceCompletionTask.organization_id,
        or_(KnowledgeGap.privacy_state == "shared",
            and_(task_private, KnowledgeGap.privacy_state == "private",
                 KnowledgeGap.owner_user_id == EvidenceCompletionTask.owner_user_id)),
    )))
    question_ok = or_(EvidenceCompletionTask.research_question_id.is_(None), exists(select(1).where(
        ResearchQuestion.id == EvidenceCompletionTask.research_question_id,
        ResearchQuestion.organization_id == EvidenceCompletionTask.organization_id,
        readable_research_question_clause(user_id),
        or_(ResearchQuestion.privacy_state == "shared",
            and_(task_private, ResearchQuestion.privacy_state == "private",
                 ResearchQuestion.owner_user_id == EvidenceCompletionTask.owner_user_id)),
    )))
    return and_(or_(EvidenceCompletionTask.privacy_state == "shared", task_private), gap_ok, question_ok)


def shared_knowledge_gap_clause() -> ColumnElement[bool]:
    """Select only gaps with no chat-request provenance for the shared section cache."""
    return and_(KnowledgeGap.privacy_state == "shared", ~exists(select(1).where(
        ConversationResearchRequest.organization_id == KnowledgeGap.organization_id,
        ConversationResearchRequest.knowledge_gap_id == KnowledgeGap.id,
    )))


def require_chat_project_owner(db, *, organization_id: UUID, project_id: UUID, user_id: UUID) -> None:
    project = db.execute(select(ResearchProject).where(
        ResearchProject.id == project_id, ResearchProject.organization_id == organization_id,
        readable_research_project_clause(user_id),
    )).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail="Research project not found")
    owners = db.execute(select(ConversationResearchRequest.user_id).where(
        ConversationResearchRequest.organization_id == organization_id,
        ConversationResearchRequest.research_project_id == project_id,
    )).scalars().all()
    if any(owner_id != user_id for owner_id in owners):
        raise HTTPException(status_code=404, detail="Research project not found")


def require_chat_gap_owner(db, *, organization_id: UUID, gap_id: UUID, user_id: UUID) -> None:
    gap = db.execute(select(KnowledgeGap).where(
        KnowledgeGap.id == gap_id,
        KnowledgeGap.organization_id == organization_id,
        readable_knowledge_gap_clause(user_id),
    )).scalar_one_or_none()
    if gap is None:
        raise HTTPException(status_code=404, detail="Knowledge gap not found")
    owners = db.execute(select(ConversationResearchRequest.user_id).where(
        ConversationResearchRequest.organization_id == organization_id,
        ConversationResearchRequest.knowledge_gap_id == gap_id,
    )).scalars().all()
    if any(owner_id != user_id for owner_id in owners):
        raise HTTPException(status_code=404, detail="Knowledge gap not found")
