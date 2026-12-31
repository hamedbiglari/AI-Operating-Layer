"""§22 consistency verification for one knowledge object.

Verifies that the knowledge content, citations, reference lists, graph data,
internal links, source inventories and current scientific evidence eligibility
agree with the canonical records they are derived from. Every check is read-only.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.entity import Entity
from app.models.evidence import Evidence
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.knowledge_internal_link import KnowledgeInternalLink
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_version import KnowledgeVersion
from app.models.publication import (
    CITATION_REQUIRED_KINDS,
    Publication,
    PublicationReference,
    PublicationSentence,
    SentenceSource,
)
from app.models.publication_integrity import is_retracted
from app.models.source import Source


def _claim_ids(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> list[UUID]:
    return list(db.scalars(select(Claim.id).where(
        Claim.organization_id == organization_id,
        Claim.knowledge_object_id == knowledge_object_id,
    )).all())


def _content_citations(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict:
    claim_ids = _claim_ids(db, organization_id, knowledge_object_id)
    if not claim_ids:
        return {"claims": 0, "claims_with_evidence": 0, "claims_without_evidence": [],
                "evidence_linked": 0, "orphan_evidence_links": 0, "orphan_evidence_sources": 0,
                "consistent": True}
    links = db.execute(select(ClaimEvidence.claim_id, ClaimEvidence.evidence_id).where(
        ClaimEvidence.organization_id == organization_id,
        ClaimEvidence.claim_id.in_(claim_ids),
    )).all()
    linked_claims = {claim_id for claim_id, _ in links}
    evidence_ids = {evidence_id for _, evidence_id in links if evidence_id is not None}
    existing_evidence: set[UUID] = set()
    if evidence_ids:
        existing_evidence = set(db.scalars(select(Evidence.id).where(
            Evidence.organization_id == organization_id,
            Evidence.id.in_(evidence_ids),
        )).all())
    orphan_links = len(evidence_ids - existing_evidence)
    source_ids = set(db.scalars(select(Evidence.source_id).where(
        Evidence.organization_id == organization_id,
        Evidence.source_id.isnot(None),
        Evidence.id.in_(existing_evidence),
    )).all()) if existing_evidence else set()
    existing_sources = set(db.scalars(select(Source.id).where(
        Source.organization_id == organization_id,
        Source.id.in_(source_ids),
    )).all()) if source_ids else set()
    orphan_sources = len(source_ids - existing_sources)
    claims_without_evidence = sorted(str(cid) for cid in claim_ids if cid not in linked_claims)
    return {
        "claims": len(claim_ids),
        "claims_with_evidence": len(linked_claims),
        "claims_without_evidence": claims_without_evidence,
        "evidence_linked": len(evidence_ids),
        "orphan_evidence_links": orphan_links,
        "orphan_evidence_sources": orphan_sources,
        "consistent": orphan_links == 0 and orphan_sources == 0,
    }


def _reference_lists(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict:
    publication = db.scalar(select(Publication).where(
        Publication.organization_id == organization_id,
        Publication.knowledge_object_id == knowledge_object_id,
        Publication.status.in_(("resolved", "published")),
    ).order_by(Publication.publication_version.desc()).limit(1))
    if publication is None:
        return {"available": False, "consistent": True,
                "note": "No resolved publication exists yet; reference lists are not applicable."}
    references = db.scalars(select(PublicationReference).where(
        PublicationReference.organization_id == organization_id,
        PublicationReference.publication_id == publication.id,
    )).all()
    reference_numbers = {row.reference_number for row in references}
    reference_source_ids = {row.source_id for row in references}
    sentences = db.scalars(select(PublicationSentence).where(
        PublicationSentence.organization_id == organization_id,
        PublicationSentence.publication_id == publication.id,
    )).all()
    dangling_citations: list[dict] = []
    uncited_required: list[str] = []
    for sentence in sentences:
        for number in (sentence.citation_numbers or []):
            if number not in reference_numbers:
                dangling_citations.append({"sentence_id": str(sentence.id), "number": number})
        if (sentence.resolved and sentence.kind in CITATION_REQUIRED_KINDS
                and not sentence.evidence_unavailable and not (sentence.citation_numbers or [])):
            uncited_required.append(str(sentence.id))
    sentence_ids = [sentence.id for sentence in sentences]
    sentence_sources = db.scalars(select(SentenceSource).where(
        SentenceSource.organization_id == organization_id,
        SentenceSource.publication_sentence_id.in_(sentence_ids),
    )).all() if sentence_ids else []
    missing_reference_sources = sorted({
        str(row.source_id) for row in sentence_sources if row.source_id not in reference_source_ids
    })
    return {
        "available": True,
        "publication_id": str(publication.id),
        "publication_version": publication.publication_version,
        "reference_rows": len(references),
        "reference_count_matches": publication.reference_count == len(references),
        "sentence_count_matches": publication.sentence_count == len(sentences),
        "dangling_citations": dangling_citations,
        "uncited_required_sentences": uncited_required,
        "sentence_sources_without_reference": missing_reference_sources,
        "consistent": (
            not dangling_citations and not uncited_required and not missing_reference_sources
            and publication.reference_count == len(references)
            and publication.sentence_count == len(sentences)
        ),
    }


def _graph_data(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict:
    graph_version = db.scalar(select(func.max(KnowledgeGraphVersion.version)).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    )) or 0
    entities = db.scalars(select(Entity).where(
        Entity.organization_id == organization_id,
        Entity.knowledge_object_id == knowledge_object_id,
    )).all()
    entity_ids = {entity.id for entity in entities}
    dangling_merges = sorted(
        str(entity.id) for entity in entities
        if entity.merged_into_entity_id is not None and entity.merged_into_entity_id not in entity_ids
    )
    return {
        "graph_version": graph_version,
        "entities": len(entities),
        "dangling_merges": dangling_merges,
        "consistent": not dangling_merges,
    }


def _internal_links(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict:
    links = db.scalars(select(KnowledgeInternalLink).where(
        KnowledgeInternalLink.organization_id == organization_id,
        KnowledgeInternalLink.source_knowledge_object_id == knowledge_object_id,
    )).all()
    approved = [link for link in links if link.status == "approved"]
    target_ids = {link.target_knowledge_object_id for link in approved if link.target_knowledge_object_id}
    existing_targets = set(db.scalars(select(KnowledgeObject.id).where(
        KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.id.in_(target_ids),
    )).all()) if target_ids else set()
    broken = sorted(str(link.id) for link in approved if link.target_knowledge_object_id not in existing_targets)
    return {
        "total": len(links),
        "approved": len(approved),
        "suggested": sum(1 for link in links if link.status == "suggested"),
        "broken_approved_links": broken,
        "consistent": not broken,
    }


def _source_inventories(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict:
    source_ids = set(db.scalars(select(Evidence.source_id).where(
        Evidence.organization_id == organization_id,
        Evidence.source_id.isnot(None),
        Evidence.id.in_(select(ClaimEvidence.evidence_id).where(
            ClaimEvidence.claim_id.in_(select(Claim.id).where(
                Claim.knowledge_object_id == knowledge_object_id)))),
    )).all())
    existing = set(db.scalars(select(Source.id).where(
        Source.organization_id == organization_id,
        Source.id.in_(source_ids),
    )).all()) if source_ids else set()
    missing = sorted(str(source_id) for source_id in source_ids - existing)
    return {"sources": len(source_ids), "missing_sources": missing, "consistent": not missing}


def _evidence_eligibility(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict:
    rows = db.execute(
        select(Evidence.id, Evidence.source_id, Source.publication_integrity_status)
        .join(Source, Source.id == Evidence.source_id)
        .where(
            Evidence.organization_id == organization_id,
            Evidence.id.in_(select(ClaimEvidence.evidence_id).where(
                ClaimEvidence.claim_id.in_(select(Claim.id).where(
                    Claim.knowledge_object_id == knowledge_object_id)))),
        )
    ).all()
    retracted_source_ids = sorted({str(source_id) for _, source_id, status in rows if is_retracted(status)})
    versions = db.scalars(select(KnowledgeVersion).where(
        KnowledgeVersion.organization_id == organization_id,
        KnowledgeVersion.knowledge_object_id == knowledge_object_id,
    )).all()
    corrected_sources: set[str] = set()
    for version in versions:
        correction = (version.snapshot or {}).get("retraction_correction") or {}
        corrected_sources.update(str(value) for value in (correction.get("retracted_source_ids") or []))
    uncorrected = sorted(set(retracted_source_ids) - corrected_sources)
    return {
        "evidence_checked": len(rows),
        "retracted_source_ids": retracted_source_ids,
        "uncorrected_retracted_source_ids": uncorrected,
        "consistent": not uncorrected,
    }


def verify_knowledge_consistency(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
) -> dict:
    topic = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == knowledge_object_id,
        KnowledgeObject.organization_id == organization_id,
    ))
    if topic is None:
        raise HTTPException(status_code=404, detail="Knowledge object not found")
    checks = {
        "content_citations": _content_citations(db, organization_id, knowledge_object_id),
        "reference_lists": _reference_lists(db, organization_id, knowledge_object_id),
        "graph_data": _graph_data(db, organization_id, knowledge_object_id),
        "internal_links": _internal_links(db, organization_id, knowledge_object_id),
        "source_inventories": _source_inventories(db, organization_id, knowledge_object_id),
        "scientific_evidence_eligibility": _evidence_eligibility(db, organization_id, knowledge_object_id),
    }
    issues = [name for name, result in checks.items() if not result.get("consistent", True)]
    return {
        "knowledge_object_id": str(topic.id),
        "knowledge_version": topic.version,
        "consistent": not issues,
        "issues": issues,
        "checks": checks,
    }