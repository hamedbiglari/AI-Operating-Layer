"""Independent tests for graph history snapshots of transient ORM rows."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.entity import Entity
from app.models.enums import (
    ClaimStatus,
    EvidenceKind,
    EvidenceRelation,
    EvidenceStatus,
    GraphNodeType,
    RelationshipOrigin,
    RelationshipStatus,
    RelationshipValidationStatus,
)
from app.models.evidence import Evidence
from app.models.relationship import Relationship
from app.models.relationship_evidence import RelationshipEvidence
from app.services.knowledge_graph_version_service import (
    snapshot_claim,
    snapshot_claim_evidence,
    snapshot_entity,
    snapshot_evidence,
    snapshot_relationship,
    snapshot_relationship_evidence,
)


ROW_ID = UUID(int=1)
SUBJECT_ID = UUID(int=2)
OBJECT_ID = UUID(int=3)
USER_ID = UUID(int=4)
SOURCE_ID = UUID(int=5)
EVIDENCE_ID = UUID(int=6)
CLAIM_ID = UUID(int=7)


@pytest.mark.parametrize(
    "snapshot",
    [snapshot_entity, snapshot_claim, snapshot_relationship,
     snapshot_claim_evidence, snapshot_relationship_evidence, snapshot_evidence],
    ids=lambda snapshot: snapshot.__name__,
)
def test_absent_row_has_no_snapshot(snapshot):
    assert snapshot(None) is None


@pytest.mark.parametrize("aliases, external_ids", [(None, None), ([], {})])
def test_entity_uses_empty_collections_for_missing_metadata(aliases, external_ids):
    row = Entity(
        id=ROW_ID, entity_type="plant", canonical_name="History topic",
        aliases=aliases, external_ids=external_ids, language=None,
    )

    assert snapshot_entity(row) == {
        "snapshot_schema": 2, "id": str(ROW_ID), "entity_type": "plant",
        "canonical_name": "History topic", "aliases": [], "external_ids": {},
        "language": None, "merged_into_entity_id": None, "merged_at": None,
        "merged_by_user_id": None,
    }
    assert row.aliases == aliases
    assert row.external_ids == external_ids


def test_entity_snapshot_retains_metadata_from_before_merge():
    row = Entity(
        id=ROW_ID, entity_type="plant", canonical_name="History topic",
        aliases=["History alias"], external_ids={"catalog": "A-12"}, language="en",
    )
    before = snapshot_entity(row)

    row.aliases.append("New alias")
    row.external_ids["catalog"] = "B-13"
    row.merged_into_entity_id = OBJECT_ID
    row.merged_at = datetime(2026, 12, 19, 9, 30, tzinfo=timezone.utc)
    row.merged_by_user_id = USER_ID

    assert before["aliases"] == ["History alias"]
    assert before["external_ids"] == {"catalog": "A-12"}
    assert before["merged_into_entity_id"] is None
    assert before["merged_at"] is None
    assert before["merged_by_user_id"] is None
    assert snapshot_entity(row) == {
        "snapshot_schema": 2, "id": str(ROW_ID), "entity_type": "plant",
        "canonical_name": "History topic", "aliases": ["History alias", "New alias"],
        "external_ids": {"catalog": "B-13"}, "language": "en",
        "merged_into_entity_id": str(OBJECT_ID), "merged_at": "2026-12-19T09:30:00+00:00",
        "merged_by_user_id": str(USER_ID),
    }


@pytest.mark.parametrize(
    "object_entity_id, object_value, expected_entity_id",
    [(OBJECT_ID, None, str(OBJECT_ID)), (None, "Mannitol", None)],
    ids=["entity-object", "literal-object"],
)
def test_claim_snapshot_preserves_object_form_and_review_state(
    object_entity_id, object_value, expected_entity_id,
):
    row = Claim(
        id=CLAIM_ID, subject_entity_id=SUBJECT_ID, predicate="contains",
        object_entity_id=object_entity_id, object_value=object_value,
        claim_type=None, section_key=None, status=ClaimStatus.DRAFT,
        evidence_strength=None, confidence=Decimal("0.000"), human_reviewed=False,
        source_generated=True, relationship_origin=None,
    )
    draft = snapshot_claim(row)

    row.status = ClaimStatus.APPROVED
    row.human_reviewed = True
    approved = snapshot_claim(row)

    assert draft == {
        "snapshot_schema": 2, "id": str(CLAIM_ID), "subject_entity_id": str(SUBJECT_ID),
        "predicate": "contains", "object_entity_id": expected_entity_id,
        "object_value": object_value, "claim_type": None, "section_key": None,
        "status": "draft", "evidence_strength": None, "confidence": 0.0,
        "human_reviewed": False, "source_generated": True, "relationship_origin": None,
    }
    assert draft["human_reviewed"] is False
    assert type(draft["confidence"]) is float
    assert type(draft["status"]) is str
    assert approved == {**draft, "status": "approved", "human_reviewed": True}
    assert approved["human_reviewed"] is True


def test_relationship_snapshot_keeps_lifecycle_and_validation_status_distinct():
    row = Relationship(
        id=ROW_ID, owner_user_id=USER_ID, subject_type=GraphNodeType.ENTITY,
        subject_id=SUBJECT_ID, predicate="contains", object_type=GraphNodeType.ENTITY,
        object_id=OBJECT_ID, status=RelationshipStatus.ACTIVE,
        validation_status=RelationshipValidationStatus.CANDIDATE,
        origin=RelationshipOrigin.EXTRACTED, confidence=Decimal("0.625"),
        source_id=SOURCE_ID, source_claim_id=CLAIM_ID,
    )
    candidate = snapshot_relationship(row)

    row.validation_status = RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED

    assert candidate == {
        "snapshot_schema": 2, "id": str(ROW_ID), "owner_user_id": str(USER_ID),
        "subject_type": "entity", "subject_id": str(SUBJECT_ID), "predicate": "contains",
        "object_type": "entity", "object_id": str(OBJECT_ID), "status": "active",
        "validation_status": "candidate", "origin": "extracted", "confidence": 0.625,
        "source_id": str(SOURCE_ID), "source_claim_id": str(CLAIM_ID),
    }
    assert snapshot_relationship(row) == {
        **candidate, "validation_status": "evidence_review_required",
    }


def test_claim_evidence_snapshot_preserves_link_fields_and_zero_weight():
    row = ClaimEvidence(
        id=ROW_ID, claim_id=CLAIM_ID, evidence_id=EVIDENCE_ID,
        relation=EvidenceRelation.SUPPORTS, weight=Decimal("0.000"), notes=None,
    )
    snapshot = snapshot_claim_evidence(row)

    assert snapshot == {
        "snapshot_schema": 2, "id": str(ROW_ID), "claim_id": str(CLAIM_ID),
        "evidence_id": str(EVIDENCE_ID), "relation": "supports", "weight": 0.0,
        "notes": None,
    }
    assert type(snapshot["weight"]) is float
    assert type(snapshot["relation"]) is str


def test_relationship_evidence_snapshot_preserves_relation_and_notes():
    row = RelationshipEvidence(
        id=ROW_ID, relationship_id=OBJECT_ID, evidence_id=EVIDENCE_ID,
        relation=EvidenceRelation.CONTRADICTS, notes="Different study population",
    )
    snapshot = snapshot_relationship_evidence(row)

    assert snapshot == {
        "snapshot_schema": 2, "id": str(ROW_ID), "relationship_id": str(OBJECT_ID),
        "evidence_id": str(EVIDENCE_ID), "relation": "contradicts",
        "notes": "Different study population",
    }
    assert type(snapshot["relation"]) is str


def test_evidence_snapshot_preserves_provenance_and_detaches_nested_location():
    document_id = UUID(int=8)
    element_id = UUID(int=9)
    chunk_id = UUID(int=10)
    row = Evidence(
        id=EVIDENCE_ID, source_id=SOURCE_ID, document_id=document_id,
        document_element_id=element_id, document_chunk_id=chunk_id,
        page_number=1, location={"sections": [{"heading": "Results"}]},
        kind=EvidenceKind.HUMAN_CLINICAL, study_type=None, summary="Measured outcome",
        sample_size=24, population="Adults", directness=None, evidence_route=None,
        evidence_about=None, subject_tested=None, extraction_note=None, basis="full_text",
        extraction_confidence=Decimal("0.875"), status=EvidenceStatus.DRAFT,
        human_reviewed=False, evidence_strength=None, source_generated=True,
    )
    draft = snapshot_evidence(row)

    row.location["sections"][0]["heading"] = "Discussion"
    row.status = EvidenceStatus.VERIFIED
    row.human_reviewed = True

    assert draft == {
        "snapshot_schema": 2, "id": str(EVIDENCE_ID), "source_id": str(SOURCE_ID),
        "document_id": str(document_id), "document_element_id": str(element_id),
        "document_chunk_id": str(chunk_id), "page_number": 1,
        "location": {"sections": [{"heading": "Results"}]}, "kind": "human_clinical",
        "study_type": None, "summary": "Measured outcome", "sample_size": 24,
        "population": "Adults", "directness": None, "evidence_route": None,
        "evidence_about": None, "subject_tested": None, "extraction_note": None,
        "basis": "full_text", "extraction_confidence": 0.875, "status": "draft",
        "human_reviewed": False, "evidence_strength": None, "source_generated": True,
    }
    assert type(draft["extraction_confidence"]) is float
    assert snapshot_evidence(row) == {
        **draft, "location": {"sections": [{"heading": "Discussion"}]},
        "status": "verified", "human_reviewed": True,
    }
