"""Validator + Reconciler for Knowledge Transfer Packages (prompt v5 §21-25, §35, §51-53; ADR-134).

Worker output -> VALIDATOR -> RECONCILER -> canonical state, deterministically and without a model:

Validation (per item, never all-or-nothing unless the package itself is unreadable or truncated):
  * the package parses as KTP v1 (unknown keys refused) and was not cut off by the output limit;
  * every claim names an entity that exists in the topic, and has at least one usable evidence item;
  * every evidence item's source/document/element belongs to the tenant, the knowledge owner and to each other;
  * the quote is found verbatim (whitespace- and case-insensitive) in text the system actually holds for that
    source — a quote it cannot find is a citation mismatch, and a source with no stored text cannot have been
    read, so nothing is accepted from it;
  * an indirect route, or evidence about a different substance, cannot be filed as direct (§35).

Reconciliation against the existing claims of the topic:
  * same subject + predicate + object  -> DUPLICATE: no second claim; the new evidence is linked to the
    existing one (one canonical claim + N evidence links, §23);
  * same subject + predicate, different object -> VARIANT: kept as its own draft claim and pointed at the
    claim(s) it differs from, for review — it may be a refinement or a contradiction, and the system does not
    decide which;
  * otherwise -> NEW claim.
  Evidence that contradicts a claim is linked as `contradicts` and the pair is recorded as an evidence conflict
  (ADR-110); nothing is overwritten and no side is chosen (§25).

Everything created is DRAFT and `source_generated`: a worker never writes approved knowledge (§51). Evidence is
deduplicated on (source, document, quote) so the same finding reported twice is one row. The whole package is
idempotent by hash.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.document_element import DocumentElement
from app.models.entity import Entity
from app.models.enums import (ClaimEvidenceStrength, ClaimStatus, EvidenceDirectness, EvidenceRelation,
                              EvidenceStatus, EvidenceStrength, RelationshipOrigin)
from app.models.evidence import Evidence
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.source import Source
from app.schemas.knowledge_transfer import EVIDENCE_ROUTES, KnowledgeTransferPackage, KTPClaim, KTPEvidence
from app.services import claim_evidence_service, conflict_service, relationship_service
from app.services import knowledge_component_audit_service
from app.services.audit import record_audit_log
from app.services.evidence_service import _element_location, _validate_provenance_chain
from app.services.knowledge_service import get_knowledge_object_or_404

DIRECT_ROUTES = ("direct_subject", "general")
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)
_ENTITY_RESOLUTION_MIN_SCORE = 0.86


@dataclass(frozen=True)
class EntityResolutionOverride:
    decision_id: UUID
    original_entity_id: UUID
    resolved_entity_id: UUID
    unknown_name: str


def _norm(text: str | None) -> str:
    """NFC, case-folded, whitespace collapsed. Used for matching only; stored text is never altered."""
    return " ".join(unicodedata.normalize("NFC", text or "").casefold().split())


def _normalized_with_offsets(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Normalize like _norm while retaining Python-character offsets into the original text."""
    normalized_chars: list[str] = []
    offsets: list[tuple[int, int]] = []
    cluster: list[str] = []
    cluster_start = 0

    def flush_cluster(end: int) -> None:
        if not cluster:
            return
        normalized = unicodedata.normalize("NFC", "".join(cluster)).casefold()
        normalized_chars.extend(normalized)
        offsets.extend([(cluster_start, end)] * len(normalized))
        cluster.clear()

    for index, char in enumerate(text):
        if cluster and not unicodedata.combining(char) and not unicodedata.category(char).startswith("M"):
            flush_cluster(index)
        if not cluster:
            cluster_start = index
        cluster.append(char)
    flush_cluster(len(text))

    collapsed_chars: list[str] = []
    collapsed_offsets: list[tuple[int, int]] = []
    index = 0
    while index < len(normalized_chars):
        if normalized_chars[index].isspace():
            end = index + 1
            while end < len(normalized_chars) and normalized_chars[end].isspace():
                end += 1
            if collapsed_chars and end < len(normalized_chars):
                collapsed_chars.append(" ")
                collapsed_offsets.append((offsets[index][0], offsets[end - 1][1]))
            index = end
            continue
        collapsed_chars.append(normalized_chars[index])
        collapsed_offsets.append(offsets[index])
        index += 1
    return "".join(collapsed_chars), collapsed_offsets


def _quote_span(text: str | None, quote: str) -> dict | None:
    if not text or not quote:
        return None
    exact_start = text.find(quote)
    if exact_start >= 0:
        return {"start_char": exact_start, "end_char": exact_start + len(quote), "match_mode": "exact"}
    normalized_text, offsets = _normalized_with_offsets(text)
    normalized_quote = _norm(quote)
    normalized_start = normalized_text.find(normalized_quote)
    if normalized_start < 0 or not normalized_quote:
        return None
    return {
        "start_char": offsets[normalized_start][0],
        "end_char": offsets[normalized_start + len(normalized_quote) - 1][1],
        "match_mode": "normalized_case_whitespace_nfc",
    }


def _table_cell_location(element: DocumentElement, quote: str) -> dict | None:
    attributes = element.attributes if isinstance(element.attributes, dict) else {}
    cells = attributes.get("cells")
    if isinstance(cells, list):
        for cell in cells:
            if not isinstance(cell, dict) or not isinstance(cell.get("text"), str):
                continue
            if _norm(quote) in _norm(cell["text"]):
                return {
                    "row": cell.get("row"),
                    "column": cell.get("col"),
                    "rowspan": cell.get("rowspan"),
                    "colspan": cell.get("colspan"),
                    "index_base": 0,
                }
    rows = attributes.get("rows")
    if isinstance(rows, list):
        for row_index, row in enumerate(rows):
            if not isinstance(row, list):
                continue
            for column_index, value in enumerate(row):
                if isinstance(value, str) and _norm(quote) in _norm(value):
                    return {"row": row_index, "column": column_index, "index_base": 0}
    return None


def _hash(
    organization_id: UUID, knowledge_object_id: UUID, raw: str,
    resolution_decision_ids: list[UUID] | None = None,
) -> str:
    material = f"{organization_id}|{knowledge_object_id}|{raw}"
    if resolution_decision_ids:
        material += "|entity-resolution:" + ",".join(sorted(str(item) for item in set(resolution_decision_ids)))
    return hashlib.sha256(material.encode()).hexdigest()


def _entities(db: Session, organization_id: UUID, knowledge_object_id: UUID) -> dict[str, Entity]:
    names: dict[str, Entity] = {}
    for e in db.execute(select(Entity).where(
        Entity.organization_id == organization_id,
        Entity.knowledge_object_id == knowledge_object_id,
        Entity.merged_into_entity_id.is_(None),
    )).scalars():
        for n in [e.canonical_name, *[a for a in (e.aliases or []) if isinstance(a, str)]]:
            names.setdefault(_norm(n), e)
    return names


def _entity_resolution_suggestions(raw_name: str, entities: list[Entity]) -> list[dict]:
    """Return ranked, review-only name matches; this never resolves or merges an Entity."""
    needle = _norm(raw_name)
    if len(needle) < 4:
        return []

    suggestions: list[dict] = []
    for entity in entities:
        labels = [entity.canonical_name, *[a for a in (entity.aliases or []) if isinstance(a, str)]]
        best: tuple[float, str] | None = None
        for label in labels:
            candidate = _norm(label)
            if not candidate or candidate == needle:
                continue
            max_possible_ratio = (2 * min(len(needle), len(candidate))) / (len(needle) + len(candidate))
            if max_possible_ratio < _ENTITY_RESOLUTION_MIN_SCORE:
                continue
            score = SequenceMatcher(None, needle, candidate, autojunk=False).ratio()
            if best is None or score > best[0]:
                best = (score, label)
        if best is not None and best[0] >= _ENTITY_RESOLUTION_MIN_SCORE:
            suggestions.append({
                "entity_id": str(entity.id),
                "canonical_name": entity.canonical_name,
                "entity_type": entity.entity_type,
                "matched_name": best[1],
                "similarity": round(best[0], 3),
                "_sort_similarity": best[0],
                "match_reason": "normalized_name_similarity",
            })
    ranked = sorted(suggestions, key=lambda x: (-x["_sort_similarity"], x["canonical_name"].casefold(), x["entity_id"]))[:5]
    return [{key: value for key, value in item.items() if key != "_sort_similarity"} for item in ranked]


def _texts(db: Session, organization_id: UUID, ev: KTPEvidence, *,
           owner_user_id: UUID) -> list[tuple[str, str, UUID | None]]:
    """(basis, text, document_id) actually stored for this evidence, in stable order."""
    source = db.execute(select(Source).where(
        Source.id == ev.source_id, Source.organization_id == organization_id,
        Source.owner_user_id == owner_user_id,
    )).scalar_one_or_none()
    if source is None:
        return []
    docs = ([db.get(Document, ev.document_id)] if ev.document_id else
            db.execute(select(Document).where(
                Document.organization_id == organization_id, Document.source_id == ev.source_id,
            ).order_by(Document.created_at, Document.id)).scalars().all())
    out: list[tuple[str, str, UUID | None]] = []
    for d in docs:
        if d is not None and d.content:
            out.append(("full_text" if source.full_text_accessed else "partial_text", d.content, d.id))
    if source.abstract:
        out.append(("abstract", source.abstract, None))
    return out


def _check_evidence(db: Session, organization_id: UUID, claim: KTPClaim, ev: KTPEvidence,
                    subject_names: set[str], owner_user_id: UUID) -> tuple[str | None, dict]:
    """Returns (rejection code or None, facts to store)."""
    try:
        _validate_provenance_chain(db, organization_id=organization_id, user_id=owner_user_id,
                                   source_id=ev.source_id,
                                   document_id=ev.document_id, document_chunk_id=None)
        location = _element_location(db, organization_id=organization_id, user_id=owner_user_id, document_id=ev.document_id,
                                     document_element_id=ev.document_element_id)
    except HTTPException as exc:
        return "SOURCE_REFERENCE_INVALID", {"detail": str(exc.detail)}
    if ev.route is not None and ev.route not in EVIDENCE_ROUTES:
        return "UNKNOWN_ROUTE", {"route": ev.route}
    if ev.directness == "direct" and ev.route is not None and ev.route not in DIRECT_ROUTES:
        return "INDIRECT_ROUTE_MARKED_DIRECT", {"route": ev.route}
    if ev.directness == "direct" and ev.about and _norm(ev.about) not in subject_names:
        # §35: evidence about mannitol is not evidence about Toranjebin unless labelled as such.
        return "EVIDENCE_ABOUT_OTHER_ENTITY_MARKED_DIRECT", {"about": ev.about}
    if ev.document_element_id is not None:
        element = db.get(DocumentElement, ev.document_element_id)
        if element is None or element.organization_id != organization_id or element.document_id != ev.document_id:
            return "SOURCE_REFERENCE_INVALID", {"document_element_id": str(ev.document_element_id)}
        if ev.page is not None and location and location.get("page") is not None and ev.page != location["page"]:
            return "PAGE_LOCATION_MISMATCH", {"provided_page": ev.page, "element_page": location["page"]}
        if not any(_norm(ev.quote) in _norm(text) for text in (element.text, element.normalized_text) if text):
            return "CITATION_LOCATION_MISMATCH", {"document_element_id": str(ev.document_element_id)}
    source = db.execute(select(Source).where(
        Source.id == ev.source_id, Source.organization_id == organization_id,
        Source.owner_user_id == owner_user_id,
    )).scalar_one_or_none()
    if source is None:
        return "SOURCE_REFERENCE_INVALID", {"detail": "The source does not belong to this knowledge owner"}
    document = db.execute(select(Document).where(
        Document.id == ev.document_id, Document.organization_id == organization_id,
    )).scalar_one_or_none() if ev.document_id else None
    location = dict(location or {})
    location.setdefault("source_id", str(ev.source_id))
    location.setdefault("source_url", source.url if source else None)
    location.setdefault("source_title", source.title if source else None)
    if ev.document_id is not None:
        location.setdefault("document_id", str(ev.document_id))
        location.setdefault("document_title", document.title if document else None)
    if ev.page is not None:
        if ev.document_element_id is not None and location.get("page") is not None:
            location.setdefault("page", ev.page)
        else:
            location["provided_page"] = ev.page
            location["page_number_basis"] = "user_supplied_without_verified_element_page"
    texts = _texts(db, organization_id, ev, owner_user_id=owner_user_id)
    if not texts:
        return "SOURCE_TEXT_UNAVAILABLE", {}
    q = _norm(ev.quote)
    matched_text = next(((basis, text, text_document_id, _quote_span(text, ev.quote))
                         for basis, text, text_document_id in texts if q in _norm(text)), None)
    if matched_text is None:
        return "CITATION_MISMATCH", {"searched": [basis for basis, _, _ in texts]}
    basis, _, text_document_id, text_span = matched_text
    matched_document = db.execute(select(Document).where(
        Document.id == text_document_id, Document.organization_id == organization_id,
    )).scalar_one_or_none() if text_document_id else None
    if text_document_id is not None:
        location.setdefault("document_id", str(text_document_id))
        location.setdefault("document_title", matched_document.title if matched_document else None)
    location["text_span"] = {
        "basis": basis,
        "document_id": str(text_document_id) if text_document_id else None,
        "page": location.get("page"),
        "provided_page": location.get("provided_page"),
        "coordinate_unit": "unicode_code_point",
        **(text_span or {}),
    }
    if ev.document_element_id is not None:
        element = db.get(DocumentElement, ev.document_element_id)
        element_span = _quote_span(element.text, ev.quote) if element else None
        element_field = "text"
        if element_span is None and element is not None:
            element_span = _quote_span(element.normalized_text, ev.quote)
            element_field = "normalized_text"
        if element is not None and element_span is not None:
            element_location = {
                "field": element_field,
                "coordinate_unit": "unicode_code_point",
                **element_span,
            }
            if element.element_type == "table":
                cell = _table_cell_location(element, ev.quote)
                if cell:
                    element_location["cell"] = cell
            location["element_text_span"] = element_location
    return None, {"basis": basis, "location": location, "document_id": text_document_id or ev.document_id}


def _evidence_row(db: Session, organization_id: UUID, ev: KTPEvidence, facts: dict, record_id: UUID) -> tuple[Evidence, bool, dict | None]:
    from app.services import knowledge_graph_version_service as graph_versions
    location = facts.get("location")
    page_number = (location or {}).get("page") or ev.page
    document_id = facts.get("document_id") or ev.document_id
    existing = db.execute(select(Evidence).where(
        Evidence.organization_id == organization_id, Evidence.source_id == ev.source_id,
        Evidence.document_id.is_(None) if document_id is None else Evidence.document_id == document_id,
        Evidence.document_element_id.is_(None) if ev.document_element_id is None
        else Evidence.document_element_id == ev.document_element_id,
        Evidence.page_number.is_(None) if page_number is None else Evidence.page_number == page_number,
        Evidence.summary == ev.quote)).scalars().first()
    if existing is not None:
        before = graph_versions.snapshot_evidence(existing)
        if location:
            old_location = existing.location if isinstance(existing.location, dict) else {}
            existing.location = {**old_location, **location}
        if existing.basis is None and facts.get("basis") in ("full_text", "abstract"):
            existing.basis = facts["basis"]
        return existing, False, before
    row = Evidence(
        organization_id=organization_id, source_id=ev.source_id, document_id=document_id,
        document_element_id=ev.document_element_id, page_number=page_number,
        location=location, study_type=ev.study_type, directness=EvidenceDirectness(ev.directness),
        evidence_strength=EvidenceStrength.VERY_LOW, status=EvidenceStatus.DRAFT, summary=ev.quote,
        sample_size=ev.sample_size, population=ev.population, evidence_route=ev.route, evidence_about=ev.about,
        basis=facts["basis"] if facts["basis"] in ("full_text", "abstract") else None,
        # machine extraction is never certain (DB CHECK ck_evidence_machine_extraction_is_not_certain)
        extraction_confidence=min(ev.confidence, 0.99) if ev.confidence is not None else None,
        extraction_note=f"knowledge transfer package {record_id}; quote verified in {facts['basis']}",
        source_generated=True, human_reviewed=False)
    db.add(row)
    db.flush()
    return row, True, None


def _link(db: Session, organization_id: UUID, claim: Claim, evidence: Evidence, relation: str,
          actor_user_id: UUID | None, graph_changes: list[dict]) -> bool:
    if db.execute(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim.id,
                                              ClaimEvidence.evidence_id == evidence.id)).scalar_one_or_none():
        return False
    from app.services import knowledge_graph_version_service as graph_versions
    relationships_before = graph_versions.claim_relationship_snapshots(db, claim_id=claim.id)
    link = ClaimEvidence(organization_id=organization_id, claim_id=claim.id, evidence_id=evidence.id,
                         relation=EvidenceRelation(relation))
    db.add(link)
    db.flush()
    graph_changes.append(graph_versions.change(
        "claim_evidence", link.id, None, graph_versions.snapshot_claim_evidence(link),
    ))
    relationship_service.reopen_validated_relationships_for_claim_change(
        db, claim_id=claim.id, organization_id=organization_id, actor_user_id=actor_user_id,
        reason="Claim evidence links changed; renewed relationship review is required.",
    )
    graph_changes.extend(graph_versions.changes_from_maps(
        "relationship", relationships_before,
        graph_versions.claim_relationship_snapshots(db, claim_id=claim.id),
    ))
    record_audit_log(db, organization_id=organization_id, user_id=actor_user_id,
                     action="claim_evidence.linked", resource_type="claim_evidence",
                     resource_id=link.id,
                     new_value={"claim_id": str(claim.id), "evidence_id": str(evidence.id),
                                "relation": relation})
    return True


def _coalesce_graph_changes(changes: list[dict]) -> list[dict]:
    """Keep the first before-state and final after-state for each graph record."""
    combined: dict[tuple[str, str], dict] = {}
    for item in changes:
        if not item:
            continue
        key = (item["kind"], item["record_id"])
        if key not in combined:
            combined[key] = dict(item)
        else:
            combined[key]["after"] = item.get("after")
    return [
        item for _, item in sorted(combined.items())
        if item.get("before") != item.get("after")
    ]


def _object_key(c: Claim) -> str:
    return f"e:{c.object_entity_id}" if c.object_entity_id else f"v:{_norm(c.object_value)}"


def ingest(db: Session, *, organization_id: UUID, knowledge_object_id: UUID, raw: str, submitted_by: str,
           execution_id: UUID | None = None, job_key: str | None = None, item_key: str | None = None,
           truncated: bool = False, actor_user_id: UUID | None = None,
           reprocessed_from_id: UUID | None = None,
           entity_resolution_overrides: dict[tuple[str, str], EntityResolutionOverride] | None = None
           ) -> KnowledgeTransferRecord:
    if actor_user_id is None:
        raise HTTPException(status_code=403, detail="A user identity is required to update private knowledge")
    get_knowledge_object_or_404(
        db, object_id=knowledge_object_id, organization_id=organization_id, user_id=actor_user_id,
    )
    from app.services import knowledge_graph_version_service as graph_versions
    graph_changes: list[dict] = []
    entity_resolution_overrides = entity_resolution_overrides or {}
    resolution_decision_ids = [override.decision_id for override in entity_resolution_overrides.values()]
    h = _hash(organization_id, knowledge_object_id, raw, resolution_decision_ids)
    existing = db.execute(select(KnowledgeTransferRecord).where(
        KnowledgeTransferRecord.organization_id == organization_id,
        KnowledgeTransferRecord.package_hash == h)).scalar_one_or_none()
    if existing is not None:
        return existing                                     # idempotent: at-least-once delivery is safe
    rec = KnowledgeTransferRecord(organization_id=organization_id, knowledge_object_id=knowledge_object_id,
                                  submitted_by=submitted_by, execution_id=execution_id, job_key=job_key,
                                  item_key=item_key, package_hash=h, raw=raw, status="invalid")

    def invalid(reason: str, details: dict | None = None) -> KnowledgeTransferRecord:
        rec.status, rec.invalid_reason, rec.validation = "invalid", reason[:500], details or {}
        db.add(rec)
        db.flush()
        knowledge_component_audit_service.audit_package_input(db, record=rec, output_truncated=truncated)
        db.commit()
        return rec

    if truncated:
        # §17: a cut-off package may have lost claims or evidence at its tail; it is kept for a resume, not used.
        return invalid("OUTPUT_TRUNCATED: the model stopped at its output limit")
    try:
        pkg = KnowledgeTransferPackage.model_validate(json.loads(_FENCE.sub("", raw)))
    except (ValueError, ValidationError) as exc:
        errors = exc.errors(include_input=False) if isinstance(exc, ValidationError) else [{"msg": str(exc)[:300]}]
        return invalid("MALFORMED: not a valid Knowledge Transfer Package v1",
                       {"errors": json.loads(json.dumps(errors, default=str))[:50]})
    if pkg.processing_status.strip().casefold() != "complete":
        # A syntactically valid partial package can omit source segments. Preserve its raw
        # output for review, but do not reconcile a subset as a completed extraction item.
        return invalid(f"OUTPUT_INCOMPLETE: {pkg.processing_status.strip()}")
    claims_by_local_id = {claim.local_id: claim for claim in pkg.claims}
    for (local_id, role), override in entity_resolution_overrides.items():
        claim = claims_by_local_id.get(local_id)
        source_name = (claim.subject if role == "subject" else claim.object_entity) if claim else None
        if source_name is None or _norm(source_name) != _norm(override.unknown_name):
            raise HTTPException(status_code=409, detail="Confirmed Entity match no longer matches the KTP claim")
    # Parsed: provisional status until reconciliation decides (set again below).
    rec.ktp_version, rec.status = pkg.ktp_version, "nothing_accepted"
    rec.reprocessed_from_id = reprocessed_from_id
    db.add(rec)
    db.flush()

    names = _entities(db, organization_id, knowledge_object_id)
    known_entities = sorted({entity.id: entity for entity in names.values()}.values(),
                            key=lambda entity: (entity.canonical_name.casefold(), str(entity.id)))
    override_entities: dict[tuple[str, str], Entity] = {}
    for slot, override in entity_resolution_overrides.items():
        entity = db.execute(select(Entity).where(
            Entity.id == override.resolved_entity_id,
            Entity.organization_id == organization_id,
            Entity.knowledge_object_id == knowledge_object_id,
        )).scalar_one_or_none()
        if entity is None or getattr(entity, "merged_into_entity_id", None) is not None:
            raise HTTPException(status_code=409, detail="Confirmed Entity match is no longer active in this topic")
        override_entities[slot] = entity
    existing_claims = db.execute(select(Claim).where(Claim.organization_id == organization_id,
                                                     Claim.knowledge_object_id == knowledge_object_id)).scalars().all()
    validation, outcomes, candidates, conflict_claims = [], [], [], set()
    affected_claim_ids: set[UUID] = set()
    for c in pkg.claims:
        verdict: dict = {"local_id": c.local_id, "rejected_evidence": []}
        subject = names.get(_norm(c.subject))
        obj_entity = names.get(_norm(c.object_entity)) if c.object_entity else None
        subject_override = entity_resolution_overrides.get((c.local_id, "subject"))
        object_override = entity_resolution_overrides.get((c.local_id, "object_entity"))
        if subject_override is not None:
            override_entity = override_entities[(c.local_id, "subject")]
            if subject is not None and subject.id != override_entity.id:
                raise HTTPException(status_code=409, detail="Confirmed Entity match conflicts with current name resolution")
            subject = override_entity
        if object_override is not None:
            override_entity = override_entities[(c.local_id, "object_entity")]
            if obj_entity is not None and obj_entity.id != override_entity.id:
                raise HTTPException(status_code=409, detail="Confirmed Entity match conflicts with current name resolution")
            obj_entity = override_entity
        applied_resolutions = []
        if subject_override is not None:
            applied_resolutions.append({
                "role": "subject", "unknown_name": c.subject,
                "decision_id": str(subject_override.decision_id),
                "original_entity_id": str(subject_override.original_entity_id),
                "resolved_entity_id": str(subject.id),
            })
        if object_override is not None:
            applied_resolutions.append({
                "role": "object_entity", "unknown_name": c.object_entity,
                "decision_id": str(object_override.decision_id),
                "original_entity_id": str(object_override.original_entity_id),
                "resolved_entity_id": str(obj_entity.id),
            })
        if applied_resolutions:
            verdict["entity_resolution_applied"] = applied_resolutions
        reason = None
        entity_resolution_suggestions = []
        if subject is None:
            reason = "UNKNOWN_ENTITY"
            candidates.append(c.subject)
            matches = _entity_resolution_suggestions(c.subject, known_entities)
            if matches:
                entity_resolution_suggestions.append({"role": "subject", "unknown_name": c.subject,
                                                      "candidates": matches})
        if c.object_entity and obj_entity is None:
            candidates.append(c.object_entity)
            if reason is None:
                reason = "UNKNOWN_OBJECT_ENTITY"
            matches = _entity_resolution_suggestions(c.object_entity, known_entities)
            if matches:
                entity_resolution_suggestions.append({"role": "object_entity", "unknown_name": c.object_entity,
                                                      "candidates": matches})
        if entity_resolution_suggestions:
            verdict["entity_resolution_suggestions"] = entity_resolution_suggestions
        if reason is None and (c.object_value is None) == (c.object_entity is None):
            reason = "OBJECT_REQUIRED"         # exactly one of object_value / object_entity (DB CHECK too)
        elif reason is None and not c.evidence:
            reason = "UNSUPPORTED_ASSERTION"
        accepted: list[tuple[KTPEvidence, dict]] = []
        if reason is None:
            subject_names = {_norm(subject.canonical_name), *(_norm(a) for a in (subject.aliases or []) if isinstance(a, str))}
            if subject_override is not None:
                subject_names.add(_norm(c.subject))
            for i, ev in enumerate(c.evidence):
                code, facts = _check_evidence(db, organization_id, c, ev, subject_names, actor_user_id)
                if code:
                    verdict["rejected_evidence"].append({"index": i, "code": code, **facts})
                else:
                    accepted.append((ev, facts))
            if not accepted:
                reason = "NO_VERIFIABLE_EVIDENCE"
        verdict["accepted"] = reason is None
        verdict["reason"] = reason
        validation.append(verdict)
        if reason is not None:
            continue

        key = f"e:{obj_entity.id}" if obj_entity else f"v:{_norm(c.object_value)}"
        same_pred = [x for x in existing_claims
                     if x.subject_entity_id == subject.id and _norm(x.predicate) == _norm(c.predicate)]
        match = next((x for x in same_pred if _object_key(x) == key), None)
        if match is not None:
            claim, kind, variant_of = match, "duplicate", []
        else:
            claim = Claim(organization_id=organization_id, knowledge_object_id=knowledge_object_id,
                          subject_entity_id=subject.id, predicate=c.predicate,
                          object_entity_id=obj_entity.id if obj_entity else None,
                          object_value=None if obj_entity else c.object_value, section_key=c.section_key,
                          claim_type=c.claim_type, status=ClaimStatus.DRAFT,
                          evidence_strength=ClaimEvidenceStrength.UNVERIFIED, source_generated=True,
                          relationship_origin=RelationshipOrigin.EXTRACTED, human_reviewed=False)
            db.add(claim)
            db.flush()
            relationship_service.sync_relationship_from_claim(
                db, claim=claim, actor_user_id=actor_user_id, origin=RelationshipOrigin.EXTRACTED,
            )
            graph_changes.append(graph_versions.change(
                "claim", claim.id, None, graph_versions.snapshot_claim(claim),
            ))
            graph_changes.extend(graph_versions.changes_from_maps(
                "relationship", {}, graph_versions.claim_relationship_snapshots(db, claim_id=claim.id),
            ))
            existing_claims.append(claim)
            variant_of = [str(x.id) for x in same_pred]
            kind = "variant" if variant_of else "new_claim"
        new_evidence, new_links, relations = 0, 0, set()
        for ev, facts in accepted:
            row, created, evidence_before = _evidence_row(db, organization_id, ev, facts, rec.id)
            new_evidence += created
            graph_changes.append(graph_versions.change(
                "evidence", row.id, evidence_before, graph_versions.snapshot_evidence(row),
            ))
            linked = _link(db, organization_id, claim, row, ev.relation, actor_user_id, graph_changes)
            new_links += linked
            if linked:
                affected_claim_ids.add(claim.id)
            relations.add(ev.relation)
        if kind == "duplicate" and new_links == 0:
            kind = "no_new_evidence"
        if "contradicts" in relations or (kind in ("duplicate", "no_new_evidence") and "supports" in relations):
            conflict_claims.add(claim.id)
        outcomes.append({"local_id": c.local_id, "outcome": kind, "claim_id": str(claim.id),
                         "variant_of": variant_of, "finding_kind": c.finding_kind,
                         "evidence_created": new_evidence, "links_created": new_links})

    accepted_n = sum(v["accepted"] for v in validation)
    rejected_any = accepted_n < len(validation) or any(v["rejected_evidence"] for v in validation)
    rec.status = ("nothing_accepted" if accepted_n == 0 else "partially_reconciled" if rejected_any else "reconciled")
    rec.validation = {"claims": validation}
    rec.reconciliation = {"claims": outcomes, "entity_candidates": sorted(set(candidates)),
                          "open_questions": pkg.open_questions, "gaps": pkg.gaps, "assumptions": pkg.assumptions,
                          "rejected_interpretations": pkg.rejected_interpretations,
                          "processing_status": pkg.processing_status}
    knowledge_component_audit_service.audit_package_input(db, record=rec, output_truncated=False)
    record_audit_log(db, organization_id=organization_id, user_id=actor_user_id, action="knowledge_transfer.reconciled",
                     resource_type="knowledge_transfer_package", resource_id=rec.id,
                     new_value={"status": rec.status, "accepted_claims": accepted_n, "submitted_by": submitted_by,
                                "reprocessed_from_id": str(reprocessed_from_id) if reprocessed_from_id else None,
                                "applied_entity_resolution_decision_ids": sorted(set(str(i) for i in resolution_decision_ids))})
    graph_versions.record_graph_revision(
        db, organization_id=organization_id, knowledge_object_ids={knowledge_object_id},
        actor_user_id=actor_user_id, change_summary="Knowledge transfer reconciled",
        changes=_coalesce_graph_changes(graph_changes),
    )
    db.commit()
    for claim_id in affected_claim_ids:
        claim_evidence_service.recompute_claim_aggregate(db, claim_id=claim_id, actor_user_id=actor_user_id)
    conflicts = []
    for claim_id in conflict_claims:
        # Records every supports/contradicts pair on the claim that is not on file yet (commits; ADR-110).
        conflicts += [str(x.id) for x in conflict_service.detect(db, organization_id=organization_id, claim_id=claim_id)]
    if conflicts:
        rec.reconciliation = {**rec.reconciliation, "conflicts_recorded": conflicts}
        db.commit()
    db.refresh(rec)
    return rec
