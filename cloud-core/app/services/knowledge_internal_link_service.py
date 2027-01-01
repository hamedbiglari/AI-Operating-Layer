"""§23 semantic internal linking between knowledge pages.

Internal links are strictly separate from external scientific citations: they live in
``knowledge_internal_links``, never in ``publication_references``, and carry no citation
number. A link is a suggestion until a human approves it; an approved link always points
at an existing knowledge page in the same tenant (broken-link prevention).
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.entity import Entity
from app.models.knowledge_internal_link import (
    INTERNAL_LINK_METHODS,
    INTERNAL_LINK_STATUSES,
    KnowledgeInternalLink,
)
from app.models.knowledge_object import KnowledgeObject, KnowledgeObjectStatus
from app.services import knowledge_equivalence_service
from app.services.audit import record_audit_log

_METHOD_CONFIDENCE = {"canonical_name": 0.95, "alias": 0.85, "multilingual": 0.8, "manual": 1.0}


def link_out(link: KnowledgeInternalLink) -> dict:
    return {
        "id": str(link.id),
        "organization_id": str(link.organization_id),
        "source_knowledge_object_id": str(link.source_knowledge_object_id),
        "target_knowledge_object_id": (
            str(link.target_knowledge_object_id) if link.target_knowledge_object_id else None
        ),
        "surface_term": link.surface_term,
        "matched_alias": link.matched_alias,
        "language": link.language,
        "match_method": link.match_method,
        "confidence": link.confidence,
        "status": link.status,
        "proposed_new_page": link.proposed_new_page,
        "proposed_page_name": link.proposed_page_name,
        "reviewed_by_user_id": str(link.reviewed_by_user_id) if link.reviewed_by_user_id else None,
        "reviewed_at": link.reviewed_at.isoformat() if link.reviewed_at else None,
        "rejection_reason": link.rejection_reason,
        "created_at": link.created_at.isoformat() if link.created_at else None,
        "updated_at": link.updated_at.isoformat() if link.updated_at else None,
        # Strict distinction: an internal link is never an external scientific citation.
        "link_kind": "internal_knowledge_link",
        "is_external_citation": False,
    }


def _get_source(db: Session, *, organization_id: UUID, knowledge_object_id: UUID) -> KnowledgeObject:
    source = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == knowledge_object_id,
        KnowledgeObject.organization_id == organization_id,
    ))
    if source is None:
        raise HTTPException(status_code=404, detail="Knowledge object not found")
    return source


def _source_text(db: Session, *, organization_id: UUID, source: KnowledgeObject) -> str:
    parts = [source.canonical_name or "", source.description or ""]
    claims = db.scalars(select(Claim).where(
        Claim.organization_id == organization_id,
        Claim.knowledge_object_id == source.id,
    )).all()
    for claim in claims:
        parts.extend([claim.predicate or "", claim.object_value or ""])
    entities = db.scalars(select(Entity).where(
        Entity.organization_id == organization_id,
        Entity.knowledge_object_id == source.id,
    )).all()
    for entity in entities:
        parts.append(entity.canonical_name or "")
        parts.extend(str(alias) for alias in (entity.aliases or []))
    return " ".join(part for part in parts if part)


def _candidate_terms(db: Session, *, organization_id: UUID, exclude_id: UUID) -> list[dict]:
    targets = db.scalars(select(KnowledgeObject).where(
        KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.id != exclude_id,
        KnowledgeObject.status != KnowledgeObjectStatus.ARCHIVED,
    )).all()
    if not targets:
        return []
    target_ids = [target.id for target in targets]
    entities = db.scalars(select(Entity).where(
        Entity.organization_id == organization_id,
        Entity.knowledge_object_id.in_(target_ids),
        Entity.merged_into_entity_id.is_(None),
    )).all()
    aliases_by_target: dict[UUID, list[str]] = {}
    for entity in entities:
        bucket = aliases_by_target.setdefault(entity.knowledge_object_id, [])
        bucket.extend(str(alias) for alias in (entity.aliases or []) if alias)
    terms: list[dict] = []
    for target in targets:
        terms.append({
            "target": target, "term": target.canonical_name, "kind": "canonical_name",
            "language": target.language,
        })
        for alias in dict.fromkeys(aliases_by_target.get(target.id, [])):
            terms.append({
                "target": target, "term": alias, "kind": "alias", "language": target.language,
            })
    return terms


def _contains_phrase(haystack: str, needle: str) -> bool:
    if not needle:
        return False
    return f" {needle} " in f" {haystack} "


def detect_candidates(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
) -> list[dict]:
    """Concept recognition over the source page's text, matched against page names and aliases."""
    source = _get_source(db, organization_id=organization_id, knowledge_object_id=knowledge_object_id)
    raw_text = _source_text(db, organization_id=organization_id, source=source)
    normalized_text = knowledge_equivalence_service.normalize_concept_name(raw_text)
    candidates: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for term in _candidate_terms(db, organization_id=organization_id, exclude_id=source.id):
        normalized_term = knowledge_equivalence_service.normalize_concept_name(term["term"])
        if not normalized_term or not _contains_phrase(normalized_text, normalized_term):
            continue
        key = (str(term["target"].id), normalized_term)
        if key in seen:
            continue
        seen.add(key)
        if term["kind"] == "canonical_name":
            method = (
                "canonical_name"
                if term["term"].casefold() in raw_text.casefold()
                else "multilingual"
            )
        else:
            method = "alias"
        candidates.append({
            "target_knowledge_object_id": str(term["target"].id),
            "target_canonical_name": term["target"].canonical_name,
            "surface_term": term["term"],
            "matched_alias": term["term"] if term["kind"] == "alias" else None,
            "language": term["language"],
            "match_method": method,
            "confidence": _METHOD_CONFIDENCE[method],
        })
    return candidates


def suggest_links(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID, actor_user_id: UUID,
) -> list[KnowledgeInternalLink]:
    """Persist new candidate links as suggestions; existing candidates are not duplicated."""
    _get_source(db, organization_id=organization_id, knowledge_object_id=knowledge_object_id)
    existing = db.scalars(select(KnowledgeInternalLink).where(
        KnowledgeInternalLink.organization_id == organization_id,
        KnowledgeInternalLink.source_knowledge_object_id == knowledge_object_id,
    )).all()
    existing_keys = {
        (str(link.target_knowledge_object_id), knowledge_equivalence_service.normalize_concept_name(link.surface_term))
        for link in existing
    }
    created: list[KnowledgeInternalLink] = []
    for candidate in detect_candidates(db, organization_id=organization_id, knowledge_object_id=knowledge_object_id):
        key = (candidate["target_knowledge_object_id"],
               knowledge_equivalence_service.normalize_concept_name(candidate["surface_term"]))
        if key in existing_keys:
            continue
        link = KnowledgeInternalLink(
            organization_id=organization_id,
            source_knowledge_object_id=knowledge_object_id,
            target_knowledge_object_id=UUID(candidate["target_knowledge_object_id"]),
            surface_term=candidate["surface_term"][:300],
            matched_alias=candidate["matched_alias"],
            language=candidate["language"],
            match_method=candidate["match_method"],
            confidence=candidate["confidence"],
            status="suggested",
        )
        db.add(link)
        created.append(link)
        existing_keys.add(key)
    db.flush()
    if created:
        record_audit_log(
            db, organization_id=organization_id, user_id=actor_user_id,
            action="knowledge_internal_link.suggested", resource_type="knowledge_object",
            resource_id=knowledge_object_id,
            new_value={"suggested": len(created)},
        )
    return created


def list_links(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID | None = None,
    status: str | None = None,
) -> list[KnowledgeInternalLink]:
    query = select(KnowledgeInternalLink).where(KnowledgeInternalLink.organization_id == organization_id)
    if knowledge_object_id is not None:
        query = query.where(KnowledgeInternalLink.source_knowledge_object_id == knowledge_object_id)
    if status is not None:
        if status not in INTERNAL_LINK_STATUSES:
            raise HTTPException(status_code=422, detail="Unknown internal link status")
        query = query.where(KnowledgeInternalLink.status == status)
    return list(db.scalars(query.order_by(KnowledgeInternalLink.created_at, KnowledgeInternalLink.id)).all())


def get_link_or_404(db: Session, *, link_id: UUID, organization_id: UUID) -> KnowledgeInternalLink:
    link = db.scalar(select(KnowledgeInternalLink).where(
        KnowledgeInternalLink.id == link_id,
        KnowledgeInternalLink.organization_id == organization_id,
    ))
    if link is None:
        raise HTTPException(status_code=404, detail="Internal link not found")
    return link


def _assert_target_in_tenant(db: Session, *, organization_id: UUID, target_id: UUID) -> KnowledgeObject:
    target = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == target_id,
        KnowledgeObject.organization_id == organization_id,
    ))
    if target is None:
        raise HTTPException(status_code=422, detail="Target knowledge page does not exist in this organization")
    return target


def create_link(
    db: Session, *, organization_id: UUID, source_knowledge_object_id: UUID,
    target_knowledge_object_id: UUID | None, surface_term: str, actor_user_id: UUID,
    matched_alias: str | None = None, language: str | None = None,
    match_method: str = "manual", status: str = "suggested",
    proposed_new_page: bool = False, proposed_page_name: str | None = None,
) -> KnowledgeInternalLink:
    source = _get_source(db, organization_id=organization_id, knowledge_object_id=source_knowledge_object_id)
    if match_method not in INTERNAL_LINK_METHODS:
        raise HTTPException(status_code=422, detail="Unknown internal link match method")
    if status not in INTERNAL_LINK_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown internal link status")
    if not surface_term or not surface_term.strip():
        raise HTTPException(status_code=422, detail="A surface term is required for an internal link")
    if target_knowledge_object_id is not None:
        if target_knowledge_object_id == source.id:
            raise HTTPException(status_code=422, detail="A knowledge page cannot link to itself")
        _assert_target_in_tenant(db, organization_id=organization_id, target_id=target_knowledge_object_id)
    elif status == "approved":
        raise HTTPException(status_code=422, detail="An approved internal link needs an existing target page")
    if target_knowledge_object_id is None and not proposed_new_page and not proposed_page_name:
        raise HTTPException(status_code=422, detail="A link without a target must propose a new page")
    link = KnowledgeInternalLink(
        organization_id=organization_id,
        source_knowledge_object_id=source.id,
        target_knowledge_object_id=target_knowledge_object_id,
        surface_term=surface_term.strip()[:300],
        matched_alias=matched_alias,
        language=language,
        match_method=match_method,
        confidence=_METHOD_CONFIDENCE[match_method],
        status=status,
        proposed_new_page=proposed_new_page or proposed_page_name is not None,
        proposed_page_name=proposed_page_name,
        reviewed_by_user_id=actor_user_id if status != "suggested" else None,
        reviewed_at=datetime.now(timezone.utc) if status != "suggested" else None,
    )
    db.add(link)
    db.flush()
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="knowledge_internal_link.created", resource_type="knowledge_internal_link",
        resource_id=link.id,
        new_value={"status": link.status, "surface_term": link.surface_term,
                   "target_knowledge_object_id": str(link.target_knowledge_object_id)
                   if link.target_knowledge_object_id else None},
    )
    return link


def approve_link(
    db: Session, *, link: KnowledgeInternalLink, actor_user_id: UUID,
) -> KnowledgeInternalLink:
    if link.target_knowledge_object_id is None:
        raise HTTPException(
            status_code=422,
            detail="A new-page proposal must first become a real page before it can be approved as a link",
        )
    _assert_target_in_tenant(
        db, organization_id=link.organization_id, target_id=link.target_knowledge_object_id,
    )
    link.status = "approved"
    link.rejection_reason = None
    link.reviewed_by_user_id = actor_user_id
    link.reviewed_at = datetime.now(timezone.utc)
    db.flush()
    record_audit_log(
        db, organization_id=link.organization_id, user_id=actor_user_id,
        action="knowledge_internal_link.approved", resource_type="knowledge_internal_link",
        resource_id=link.id,
        new_value={"target_knowledge_object_id": str(link.target_knowledge_object_id)},
    )
    return link


def reject_link(
    db: Session, *, link: KnowledgeInternalLink, actor_user_id: UUID, reason: str | None = None,
) -> KnowledgeInternalLink:
    link.status = "rejected"
    link.rejection_reason = reason
    link.reviewed_by_user_id = actor_user_id
    link.reviewed_at = datetime.now(timezone.utc)
    db.flush()
    record_audit_log(
        db, organization_id=link.organization_id, user_id=actor_user_id,
        action="knowledge_internal_link.rejected", resource_type="knowledge_internal_link",
        resource_id=link.id, new_value={"reason": reason},
    )
    return link


def edit_link(
    db: Session, *, link: KnowledgeInternalLink, actor_user_id: UUID,
    surface_term: str | None = None, matched_alias: str | None = None,
    target_knowledge_object_id: UUID | None = None, proposed_page_name: str | None = None,
) -> KnowledgeInternalLink:
    # Validate the entire edit before mutating the ORM object. A rejected
    # request must not leave dirty fields that a later flush could persist.
    if surface_term is not None and not surface_term.strip():
        raise HTTPException(status_code=422, detail="A surface term cannot be empty")
    if target_knowledge_object_id is not None:
        if target_knowledge_object_id == link.source_knowledge_object_id:
            raise HTTPException(status_code=422, detail="A knowledge page cannot link to itself")
        _assert_target_in_tenant(
            db, organization_id=link.organization_id, target_id=target_knowledge_object_id,
        )
    if surface_term is not None:
        link.surface_term = surface_term.strip()[:300]
    if matched_alias is not None:
        link.matched_alias = matched_alias
    if target_knowledge_object_id is not None:
        link.target_knowledge_object_id = target_knowledge_object_id
        link.proposed_new_page = False
        link.proposed_page_name = None
    if proposed_page_name is not None:
        link.proposed_page_name = proposed_page_name
        link.proposed_new_page = True
    db.flush()
    record_audit_log(
        db, organization_id=link.organization_id, user_id=actor_user_id,
        action="knowledge_internal_link.edited", resource_type="knowledge_internal_link",
        resource_id=link.id, new_value={"surface_term": link.surface_term,
                                        "target_knowledge_object_id": str(link.target_knowledge_object_id)
                                        if link.target_knowledge_object_id else None},
    )
    return link


def propose_new_page(
    db: Session, *, organization_id: UUID, source_knowledge_object_id: UUID,
    term: str, actor_user_id: UUID,
) -> KnowledgeInternalLink:
    """A term with no existing page becomes a new-page proposal rather than a broken link."""
    if not term or not term.strip():
        raise HTTPException(status_code=422, detail="A term is required for a new page proposal")
    return create_link(
        db, organization_id=organization_id, source_knowledge_object_id=source_knowledge_object_id,
        target_knowledge_object_id=None, surface_term=term.strip(), actor_user_id=actor_user_id,
        match_method="manual", status="suggested", proposed_new_page=True,
        proposed_page_name=term.strip()[:300],
    )