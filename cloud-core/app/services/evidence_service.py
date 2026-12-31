"""
Evidence service.

Tenant isolation for an Evidence row follows the same two/three-step
discipline established for Claim (subject/object entities) and Document
(source_id) in earlier phases: `source_id` must belong to the caller's
org, and if `document_id` and/or `document_chunk_id` are given, they
must ALSO belong to the caller's org — AND `document_chunk_id`, if
given, must belong to `document_id` (not just to a sibling document in
the same org), AND `document_id` must belong to `source_id` (not just
to a sibling source in the same org). Skipping any one of these checks
would let a caller attach an Evidence row to another org's Document, or
mismatch a chunk to the wrong document, entirely undetected.
"""

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.schemas.common import SortDirection, SortParams, apply_sort

from app.models.enums import EvidenceStatus
from app.models.evidence import Evidence
from app.models.source import Source
from app.services.audit import record_audit_log
from app.services.document_chunk_service import get_chunk_or_404
from app.services.document_service import get_document_or_404
from app.services.source_service import get_source_or_404


def _record_evidence_graph_change(
    db: Session, *, evidence: Evidence, before: dict | None,
    actor_user_id: UUID | None, summary: str,
) -> None:
    """Record evidence changes in each Knowledge Object graph that currently uses it."""
    from app.models.claim import Claim
    from app.models.claim_evidence import ClaimEvidence
    from app.models.knowledge_object import KnowledgeObject
    from app.models.relationship import Relationship
    from app.models.relationship_evidence import RelationshipEvidence
    from app.services import knowledge_graph_version_service as graph_versions
    owner_user_id = db.scalar(select(Source.owner_user_id).where(
        Source.id == evidence.source_id,
        Source.organization_id == evidence.organization_id,
    ))
    if owner_user_id is None:
        return

    topic_ids = set(db.scalars(
        select(Claim.knowledge_object_id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == Claim.id)
        .join(KnowledgeObject, KnowledgeObject.id == Claim.knowledge_object_id)
        .where(ClaimEvidence.evidence_id == evidence.id, Claim.organization_id == evidence.organization_id)
        .where(KnowledgeObject.organization_id == evidence.organization_id,
               KnowledgeObject.owner_user_id == owner_user_id)
    ).all())
    relationship_ids = set(db.scalars(
        select(Relationship.id)
        .join(RelationshipEvidence, RelationshipEvidence.relationship_id == Relationship.id)
        .where(RelationshipEvidence.evidence_id == evidence.id,
               Relationship.organization_id == evidence.organization_id)
        .where(Relationship.owner_user_id == owner_user_id)
    ).all())
    relationship_ids.update(db.scalars(
        select(Relationship.id)
        .join(Claim, Claim.id == Relationship.source_claim_id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == Claim.id)
        .where(ClaimEvidence.evidence_id == evidence.id, Claim.organization_id == evidence.organization_id,
               Relationship.organization_id == evidence.organization_id)
        .where(Relationship.owner_user_id == owner_user_id)
    ).all())
    for relationship_id in relationship_ids:
        relationship = db.get(Relationship, relationship_id)
        if relationship is not None:
            topic_ids.update(graph_versions.relationship_topic_ids(db, relationship))
    if topic_ids:
        graph_versions.record_graph_revision(
            db, organization_id=evidence.organization_id, knowledge_object_ids=topic_ids,
            actor_user_id=actor_user_id, change_summary=summary,
            changes=[graph_versions.change("evidence", evidence.id, before,
                                           graph_versions.snapshot_evidence(evidence))],
        )


def _validate_provenance_chain(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    source_id: UUID,
    document_id: UUID | None,
    document_chunk_id: UUID | None,
) -> None:
    get_source_or_404(db, source_id=source_id, organization_id=organization_id, user_id=user_id)

    if document_id is not None:
        document = get_document_or_404(
            db, document_id=document_id, organization_id=organization_id, user_id=user_id,
        )
        if document.source_id != source_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="document_id does not belong to the given source_id",
            )

    if document_chunk_id is not None:
        if document_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="document_chunk_id requires document_id to also be provided",
            )
        chunk = get_chunk_or_404(db, chunk_id=document_chunk_id, organization_id=organization_id)
        if chunk.document_id != document_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="document_chunk_id does not belong to the given document_id",
            )


def _element_location(db: Session, *, organization_id: UUID, user_id: UUID, document_id: UUID | None,
                      document_element_id: UUID | None) -> dict | None:
    """Return an immutable, tenant-checked locator snapshot for one CDR element."""
    if document_element_id is None:
        return None
    from app.models.document_artifact import DocumentConversion
    from app.models.document import Document
    from app.models.document_element import DocumentElement

    if document_id is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="document_element_id requires document_id to also be provided")
    document = get_document_or_404(
        db, document_id=document_id, organization_id=organization_id, user_id=user_id,
    )
    el = db.execute(select(DocumentElement).where(
        DocumentElement.id == document_element_id,
        DocumentElement.organization_id == organization_id)).scalar_one_or_none()
    if el is None:
        owned_element = db.execute(select(DocumentElement).join(
            Document, Document.id == DocumentElement.document_id,
        ).join(Source, Source.id == Document.source_id).where(
            DocumentElement.id == document_element_id,
            DocumentElement.organization_id == organization_id,
            Document.organization_id == organization_id,
            Source.organization_id == organization_id,
            Source.owner_user_id == user_id,
        )).scalar_one_or_none()
        if owned_element is not None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                                detail="Document element does not belong to the given document")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document element not found")
    if el.document_id != document.id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            detail="document_element_id does not belong to the given document_id")
    source = db.execute(select(Source).where(
        Source.id == document.source_id, Source.organization_id == organization_id,
        Source.owner_user_id == user_id,
    )).scalar_one_or_none()
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found")
    conv = db.get(DocumentConversion, el.conversion_id)
    attributes = el.attributes if isinstance(el.attributes, dict) else {}
    locator_keys = (
        "anchor", "anchor_id", "href", "label", "section", "section_title", "heading",
        "reference", "number", "equation_number", "image_index", "role", "name", "strategy",
    )
    locator_attributes = {
        key: attributes[key]
        for key in locator_keys
        if isinstance(attributes.get(key), (str, int, float, bool))
    }
    section_path: list[dict] = []
    if el.element_type == "heading" and el.text:
        section_path.append({"block_id": el.block_id, "level": el.level, "title": el.text})
    parent_block_id = el.parent_block_id
    visited = {el.block_id}
    while parent_block_id and parent_block_id not in visited and len(visited) < 64:
        visited.add(parent_block_id)
        parents = db.execute(select(DocumentElement).where(
            DocumentElement.organization_id == organization_id,
            DocumentElement.conversion_id == el.conversion_id,
            DocumentElement.block_id == parent_block_id,
        ).order_by(DocumentElement.reading_order).limit(2)).scalars().all()
        # Ambiguous block IDs cannot support an exact section chain.
        if len(parents) != 1:
            break
        parent = parents[0]
        if parent.element_type == "heading" and parent.text:
            section_path.append({"block_id": parent.block_id, "level": parent.level, "title": parent.text})
        parent_block_id = parent.parent_block_id
    section_path.reverse()

    locator = {
        "source_id": str(source.id),
        "source_url": source.url,
        "document_id": str(document.id),
        "document_title": document.title,
        "page": el.page,
        "bbox": el.bbox,
        "block_id": el.block_id,
        "parent_block_id": el.parent_block_id,
        "level": el.level,
        "reading_order": el.reading_order,
        "element_type": el.element_type,
        "conversion_id": str(el.conversion_id),
        "provider": conv.layout_provider if conv else None,
        "provider_version": conv.layout_provider_version if conv else None,
        "extraction_confidence": el.confidence,
        "locator_attributes": locator_attributes,
    }
    if section_path:
        locator["section_path"] = section_path
    if el.element_type == "table":
        table = {key: attributes.get(key) for key in (
            "strategy", "n_rows", "n_cols", "header_rows", "header_rows_inferred",
        ) if attributes.get(key) is not None}
        locator["table"] = {"block_id": el.block_id, **table}
    return locator


def list_evidence(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    source_id: UUID | None,
    document_id: UUID | None,
    study_type: str | None,
    status_filter: EvidenceStatus | None,
    sort: SortParams | None = None,
    limit: int,
    offset: int,
    kind=None,
) -> tuple[list[Evidence], int]:
    base = select(Evidence).join(Source, Source.id == Evidence.source_id).where(
        Evidence.organization_id == organization_id,
        Source.organization_id == organization_id,
        Source.owner_user_id == user_id,
    )
    if source_id:
        base = base.where(Evidence.source_id == source_id)
    if document_id:
        base = base.where(Evidence.document_id == document_id)
    if study_type:
        base = base.where(Evidence.study_type == study_type)
    if status_filter:
        base = base.where(Evidence.status == status_filter)
    if kind:
        base = base.where(Evidence.kind == kind)

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, Evidence, sort, "created_at", SortDirection.DESC).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return list(rows), total


def get_evidence_or_404(db: Session, *, evidence_id: UUID, organization_id: UUID, user_id: UUID) -> Evidence:
    evidence = db.execute(select(Evidence).join(Source, Source.id == Evidence.source_id).where(
        Evidence.id == evidence_id,
        Evidence.organization_id == organization_id,
        Source.organization_id == organization_id,
        Source.owner_user_id == user_id,
    )).scalar_one_or_none()
    if evidence is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence not found")
    return evidence


def _assert_source_evidence_eligible(db: Session, *, organization_id: UUID, source_id: UUID) -> None:
    """Publication-integrity eligibility gate (master prompt section 20.5).

    A source whose publication is formally retracted (retracted, partially
    retracted or withdrawn) may never contribute scientific evidence. Checked
    on create and on the transition to VERIFIED, so a retraction recorded after
    the evidence was drafted still blocks it.
    """
    from app.services.publication_integrity_service import source_excluded_from_scientific_use

    source = db.get(Source, source_id)
    if source is None or source.organization_id != organization_id:
        return
    if source_excluded_from_scientific_use(source):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Source publication integrity status '{source.publication_integrity_status}' excludes "
                "scientific evidence: retracted publications cannot contribute reported findings."
            ),
        )


def create_evidence(
    db: Session,
    *,
    organization_id: UUID,
    source_id: UUID,
    document_id: UUID | None,
    document_chunk_id: UUID | None,
    study_type: str | None,
    directness,
    evidence_strength,
    summary: str,
    sample_size: int | None,
    population: str | None,
    actor_user_id: UUID,
    document_element_id: UUID | None = None,
    kind=None,
) -> Evidence:
    _validate_provenance_chain(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        source_id=source_id,
        document_id=document_id,
        document_chunk_id=document_chunk_id,
    )
    _assert_source_evidence_eligible(db, organization_id=organization_id, source_id=source_id)
    location = _element_location(db, organization_id=organization_id, user_id=actor_user_id, document_id=document_id,
                                 document_element_id=document_element_id)

    evidence = Evidence(
        organization_id=organization_id,
        source_id=source_id,
        document_id=document_id,
        document_chunk_id=document_chunk_id,
        study_type=study_type,
        kind=kind,
        directness=directness,
        evidence_strength=evidence_strength,
        status=EvidenceStatus.DRAFT,
        summary=summary,
        sample_size=sample_size,
        population=population,
        source_generated=False,
        human_reviewed=False,
        document_element_id=document_element_id,
        page_number=location.get("page") if location else None,
        location=location,
    )
    db.add(evidence)
    db.flush()

    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="evidence.created",
        resource_type="evidence",
        resource_id=evidence.id,
        new_value={"study_type": evidence.study_type, "status": evidence.status.value},
    )
    db.commit()
    db.refresh(evidence)
    return evidence


def update_evidence(
    db: Session,
    *,
    evidence: Evidence,
    actor_user_id: UUID,
    **fields,
) -> Evidence:
    from app.services import knowledge_graph_version_service as graph_versions

    evidence_before = graph_versions.snapshot_evidence(evidence)
    old_value = {"summary": evidence.summary, "evidence_strength": evidence.evidence_strength.value}
    changed = any(
        value is not None and getattr(evidence, field_name) != value
        for field_name, value in fields.items()
    )

    new_document_id = fields.get("document_id", evidence.document_id)
    new_chunk_id = fields.get("document_chunk_id", evidence.document_chunk_id)
    if "document_id" in fields or "document_chunk_id" in fields:
        _validate_provenance_chain(
            db,
            organization_id=evidence.organization_id,
            user_id=actor_user_id,
            source_id=evidence.source_id,
            document_id=new_document_id,
            document_chunk_id=new_chunk_id,
        )

    for field_name, value in fields.items():
        if value is None:
            continue
        setattr(evidence, field_name, value)

    if changed:
        from app.services.relationship_service import reopen_validated_relationships_for_evidence_change

        reopen_validated_relationships_for_evidence_change(
            db,
            evidence_id=evidence.id,
            organization_id=evidence.organization_id,
            actor_user_id=actor_user_id,
            reason="Linked evidence content or provenance changed; renewed relationship review is required.",
        )

    db.flush()
    record_audit_log(
        db,
        organization_id=evidence.organization_id,
        user_id=actor_user_id,
        action="evidence.updated",
        resource_type="evidence",
        resource_id=evidence.id,
        old_value=old_value,
        new_value={"summary": evidence.summary, "evidence_strength": evidence.evidence_strength.value},
    )
    if changed:
        _record_evidence_graph_change(
            db, evidence=evidence, before=evidence_before, actor_user_id=actor_user_id,
            summary="Linked evidence content or provenance updated",
        )
    db.commit()
    db.refresh(evidence)
    return evidence


def review_evidence(
    db: Session,
    *,
    evidence: Evidence,
    status: EvidenceStatus,
    evidence_strength,
    note: str | None,
    actor_user_id: UUID,
) -> Evidence:
    """The one path that transitions an Evidence row's review status.
    Only terminal human decisions (VERIFIED or REJECTED) set
    human_reviewed=True. DRAFT and PENDING_REVIEW are queue states and must
    remain unreviewed. Recomputes the aggregate of every Claim linked to this
    Evidence afterward, since VERIFIED-ness is exactly the gate
    recompute_claim_aggregate uses to decide which links count."""
    from app.services.claim_evidence_service import recompute_claim_aggregate
    from app.services import knowledge_graph_version_service as graph_versions

    if status == EvidenceStatus.VERIFIED:
        _assert_source_evidence_eligible(
            db, organization_id=evidence.organization_id, source_id=evidence.source_id,
        )

    evidence_before = graph_versions.snapshot_evidence(evidence)
    old_value = {"status": evidence.status.value, "human_reviewed": evidence.human_reviewed}
    changed = (
        evidence.status != status
        or not evidence.human_reviewed
        or (evidence_strength is not None and evidence.evidence_strength != evidence_strength)
    )

    evidence.status = status
    evidence.human_reviewed = status in (EvidenceStatus.VERIFIED, EvidenceStatus.REJECTED)
    if evidence_strength is not None:
        evidence.evidence_strength = evidence_strength

    if changed:
        from app.services.relationship_service import reopen_validated_relationships_for_evidence_change

        reopen_validated_relationships_for_evidence_change(
            db,
            evidence_id=evidence.id,
            organization_id=evidence.organization_id,
            actor_user_id=actor_user_id,
            reason="Linked evidence review status or assessment changed; renewed relationship review is required.",
        )

    db.flush()
    record_audit_log(
        db,
        organization_id=evidence.organization_id,
        user_id=actor_user_id,
        action="evidence.reviewed",
        resource_type="evidence",
        resource_id=evidence.id,
        old_value=old_value,
        new_value={"status": evidence.status.value, "human_reviewed": evidence.human_reviewed, "note": note},
    )
    if changed:
        _record_evidence_graph_change(
            db, evidence=evidence, before=evidence_before, actor_user_id=actor_user_id,
            summary="Linked evidence review state changed",
        )
    db.commit()
    db.refresh(evidence)

    for link in list(evidence.claim_links):
        recompute_claim_aggregate(db, claim_id=link.claim_id, actor_user_id=actor_user_id)

    return evidence
