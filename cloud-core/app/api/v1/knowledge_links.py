"""§23 semantic internal knowledge link endpoints.

Internal links are strictly distinct from external scientific citations.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.enums import KNOWLEDGE_EDITOR_ROLES
from app.models.user import User
from app.security.dependencies import get_current_user, require_roles
from app.services import knowledge_internal_link_service

router = APIRouter(prefix="/knowledge-links", tags=["knowledge-links"])


class InternalLinkCreate(BaseModel):
    source_knowledge_object_id: UUID
    target_knowledge_object_id: UUID | None = None
    surface_term: str = Field(min_length=1, max_length=300)
    matched_alias: str | None = None
    language: str | None = None
    match_method: str = "manual"
    status: str = "suggested"
    proposed_new_page: bool = False
    proposed_page_name: str | None = None


class InternalLinkEdit(BaseModel):
    surface_term: str | None = None
    matched_alias: str | None = None
    target_knowledge_object_id: UUID | None = None
    proposed_page_name: str | None = None


class InternalLinkReject(BaseModel):
    reason: str | None = None


class SuggestIn(BaseModel):
    knowledge_object_id: UUID


class ProposeNewPageIn(BaseModel):
    source_knowledge_object_id: UUID
    term: str = Field(min_length=1, max_length=300)


@router.get("")
def list_internal_links(
    knowledge_object_id: UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    links = knowledge_internal_link_service.list_links(
        db, organization_id=current_user.organization_id,
        knowledge_object_id=knowledge_object_id, status=status_filter,
    )
    return {"items": [knowledge_internal_link_service.link_out(link) for link in links], "total": len(links)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_internal_link(
    payload: InternalLinkCreate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    link = knowledge_internal_link_service.create_link(
        db, organization_id=current_user.organization_id,
        source_knowledge_object_id=payload.source_knowledge_object_id,
        target_knowledge_object_id=payload.target_knowledge_object_id,
        surface_term=payload.surface_term, actor_user_id=current_user.id,
        matched_alias=payload.matched_alias, language=payload.language,
        match_method=payload.match_method, status=payload.status,
        proposed_new_page=payload.proposed_new_page, proposed_page_name=payload.proposed_page_name,
    )
    db.commit()
    db.refresh(link)
    return knowledge_internal_link_service.link_out(link)


@router.post("/suggest")
def suggest_internal_links(
    payload: SuggestIn,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    created = knowledge_internal_link_service.suggest_links(
        db, organization_id=current_user.organization_id,
        knowledge_object_id=payload.knowledge_object_id, actor_user_id=current_user.id,
    )
    db.commit()
    return {"items": [knowledge_internal_link_service.link_out(link) for link in created],
            "created": len(created)}


@router.post("/propose-new-page", status_code=status.HTTP_201_CREATED)
def propose_new_page(
    payload: ProposeNewPageIn,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    link = knowledge_internal_link_service.propose_new_page(
        db, organization_id=current_user.organization_id,
        source_knowledge_object_id=payload.source_knowledge_object_id,
        term=payload.term, actor_user_id=current_user.id,
    )
    db.commit()
    db.refresh(link)
    return knowledge_internal_link_service.link_out(link)


@router.post("/{link_id}/approve")
def approve_internal_link(
    link_id: UUID,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    link = knowledge_internal_link_service.get_link_or_404(
        db, link_id=link_id, organization_id=current_user.organization_id,
    )
    knowledge_internal_link_service.approve_link(db, link=link, actor_user_id=current_user.id)
    db.commit()
    db.refresh(link)
    return knowledge_internal_link_service.link_out(link)


@router.post("/{link_id}/reject")
def reject_internal_link(
    link_id: UUID,
    payload: InternalLinkReject,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    link = knowledge_internal_link_service.get_link_or_404(
        db, link_id=link_id, organization_id=current_user.organization_id,
    )
    knowledge_internal_link_service.reject_link(
        db, link=link, actor_user_id=current_user.id, reason=payload.reason,
    )
    db.commit()
    db.refresh(link)
    return knowledge_internal_link_service.link_out(link)


@router.patch("/{link_id}")
def edit_internal_link(
    link_id: UUID,
    payload: InternalLinkEdit,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    link = knowledge_internal_link_service.get_link_or_404(
        db, link_id=link_id, organization_id=current_user.organization_id,
    )
    knowledge_internal_link_service.edit_link(
        db, link=link, actor_user_id=current_user.id,
        surface_term=payload.surface_term, matched_alias=payload.matched_alias,
        target_knowledge_object_id=payload.target_knowledge_object_id,
        proposed_page_name=payload.proposed_page_name,
    )
    db.commit()
    db.refresh(link)
    return knowledge_internal_link_service.link_out(link)