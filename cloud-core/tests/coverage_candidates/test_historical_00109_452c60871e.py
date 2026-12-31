from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.enums import EvidenceStatus, EvidenceStrength
from app.models.evidence import Evidence
from app.models.organization import Organization
from app.models.source import Source
from app.schemas.knowledge_transfer import KTPEvidence
from app.services.knowledge_reconciliation_service import _evidence_row


@pytest.fixture
def evidence_source(db_session):
    organization = Organization(name="Evidence regression", slug=f"evidence-{uuid4().hex}")
    db_session.add(organization)
    db_session.flush()
    source = Source(
        organization_id=organization.id,
        source_type="scientific_paper",
        title="Mannitol analysis",
    )
    db_session.add(source)
    db_session.flush()
    return source


def test_evidence_row_persists_draft_and_merges_provenance_without_overwriting_basis(
    db_session, evidence_source
):
    organization_id = evidence_source.organization_id
    citation = KTPEvidence(
        source_id=evidence_source.id,
        page=2,
        quote="The principal sugar alcohol was mannitol.",
        confidence=1.0,
    )
    record_id = uuid4()
    row, created, _before = _evidence_row(
        db_session,
        organization_id,
        citation,
        {"basis": "full_text", "location": {"page": 2, "section": "Results", "block_id": "old"}},
        record_id,
    )
    assert created is True
    db_session.refresh(row)
    evidence_id = row.id
    assert row.status == EvidenceStatus.DRAFT
    assert row.evidence_strength == EvidenceStrength.VERY_LOW
    assert row.source_generated is True
    assert row.human_reviewed is False
    assert row.summary == citation.quote
    assert row.page_number == 2
    assert row.basis == "full_text"
    assert row.extraction_confidence == Decimal("0.990")
    assert row.extraction_note == f"knowledge transfer package {record_id}; quote verified in full_text"

    merged, created, _before = _evidence_row(
        db_session,
        organization_id,
        citation,
        {"basis": "abstract", "location": {"page": 2, "block_id": "new", "text_span": {"start": 10}}},
        uuid4(),
    )
    assert created is False
    assert merged.id == evidence_id
    db_session.flush()
    db_session.expire_all()
    persisted = db_session.execute(
        select(Evidence).where(Evidence.source_id == citation.source_id)
    ).scalar_one()
    assert persisted.id == evidence_id
    assert persisted.location == {
        "page": 2,
        "section": "Results",
        "block_id": "new",
        "text_span": {"start": 10},
    }
    assert persisted.basis == "full_text"
    assert persisted.extraction_note == f"knowledge transfer package {record_id}; quote verified in full_text"


def test_evidence_row_reuses_unlocated_row_and_backfills_provenance(db_session, evidence_source):
    organization_id = evidence_source.organization_id
    citation = KTPEvidence(
        source_id=evidence_source.id,
        quote="Mannitol was present in the tested samples.",
    )
    row, created, _before = _evidence_row(db_session, organization_id, citation, {"basis": "metadata"}, uuid4())
    assert created is True
    db_session.refresh(row)
    evidence_id = row.id
    assert row.location is None
    assert row.basis is None

    replayed, created, _before = _evidence_row(
        db_session, organization_id, citation, {"basis": "metadata", "location": {}}, uuid4()
    )
    assert created is False
    assert replayed.id == evidence_id
    db_session.flush()
    db_session.refresh(replayed)
    assert replayed.location is None
    assert replayed.basis is None

    location = {"section": "Abstract", "text_span": {"start": 0, "end": len(citation.quote)}}
    backfilled, created, _before = _evidence_row(
        db_session, organization_id, citation, {"basis": "abstract", "location": location}, uuid4()
    )
    assert created is False
    assert backfilled.id == evidence_id
    db_session.flush()
    db_session.expire_all()
    persisted = db_session.execute(
        select(Evidence).where(Evidence.source_id == citation.source_id)
    ).scalar_one()
    assert persisted.id == evidence_id
    assert persisted.location == location
    assert persisted.basis == "abstract"
