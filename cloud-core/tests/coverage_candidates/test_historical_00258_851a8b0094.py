"""Database regressions for stored KTP evidence text and provenance."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.document import Document
from app.models.enums import EvidenceStatus, EvidenceStrength
from app.models.evidence import Evidence
from app.models.organization import Organization
from app.models.source import Source
from app.models.user import User
from app.schemas.knowledge_transfer import KTPEvidence
from app.services.knowledge_reconciliation_service import _evidence_row, _texts


QUOTE = "The sample contained mannitol."
ABSTRACT = "The study analyzed sugar alcohols in the sample."


@pytest.fixture
def evidence_source(db_session):
    token = uuid4().hex
    organization = Organization(name="KTP regression tenant", slug=f"ktp-{token}")
    db_session.add(organization)
    db_session.flush()

    owner = User(
        organization_id=organization.id,
        email=f"ktp-{token}@example.invalid",
        name="Source owner",
    )
    db_session.add(owner)
    db_session.flush()

    source = Source(
        organization_id=organization.id,
        owner_user_id=owner.id,
        source_type="scientific_paper",
        title="Stored KTP evidence",
        abstract=ABSTRACT,
    )
    db_session.add(source)
    db_session.flush()
    return source


@pytest.mark.parametrize("scope", ["missing-source", "wrong-owner", "wrong-tenant"])
def test_texts_returns_no_text_outside_source_scope(db_session, evidence_source, scope):
    source_id = evidence_source.id
    organization_id = evidence_source.organization_id
    owner_user_id = evidence_source.owner_user_id
    if scope == "missing-source":
        source_id = uuid4()
    elif scope == "wrong-owner":
        owner_user_id = uuid4()
    else:
        organization_id = uuid4()

    evidence = KTPEvidence(source_id=source_id, quote=QUOTE)

    assert _texts(db_session, organization_id, evidence, owner_user_id=owner_user_id) == []


@pytest.mark.parametrize(
    ("full_text_accessed", "basis"),
    [(True, "full_text"), (False, "partial_text")],
)
def test_texts_omits_empty_documents_and_appends_abstract_in_stable_order(
    db_session, evidence_source, full_text_accessed, basis
):
    source = evidence_source
    source.full_text_accessed = full_text_accessed
    source.full_text_origin = 'user_upload' if full_text_accessed else None
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    later = Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title="Later document",
        content="The results were replicated.",
        created_at=start + timedelta(days=2),
    )
    empty = Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title="Document without extracted text",
        content="",
        created_at=start + timedelta(days=1),
    )
    earlier = Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title="Earlier document",
        content=QUOTE,
        created_at=start,
    )
    db_session.add_all([later, empty, earlier])
    db_session.flush()
    evidence = KTPEvidence(source_id=source.id, quote=QUOTE)

    assert _texts(
        db_session, source.organization_id, evidence, owner_user_id=source.owner_user_id
    ) == [
        (basis, QUOTE, earlier.id),
        (basis, "The results were replicated.", later.id),
        ("abstract", ABSTRACT, None),
    ]

    selected = evidence.model_copy(update={"document_id": later.id})
    assert _texts(
        db_session, source.organization_id, selected, owner_user_id=source.owner_user_id
    ) == [(basis, "The results were replicated.", later.id), ("abstract", ABSTRACT, None)]


def test_texts_falls_back_to_abstract_for_missing_document(db_session, evidence_source):
    source = evidence_source
    evidence = KTPEvidence(source_id=source.id, document_id=uuid4(), quote=QUOTE)

    assert _texts(
        db_session, source.organization_id, evidence, owner_user_id=source.owner_user_id
    ) == [("abstract", ABSTRACT, None)]


def test_evidence_row_persists_draft_and_merges_provenance_without_overwriting_basis(
    db_session, evidence_source
):
    source = evidence_source
    evidence = KTPEvidence(source_id=source.id, quote=QUOTE, confidence=1.0)
    record_id = uuid4()

    row, created, _before = _evidence_row(
        db_session,
        source.organization_id,
        evidence,
        {"basis": "abstract", "location": {"quote_start": 4}},
        record_id,
    )
    assert created is True
    db_session.refresh(row)
    assert row.status == EvidenceStatus.DRAFT
    assert row.evidence_strength == EvidenceStrength.VERY_LOW
    assert row.source_generated is True
    assert row.human_reviewed is False
    assert row.summary == QUOTE
    assert row.extraction_confidence == Decimal("0.990")
    assert row.basis == "abstract"
    assert row.location == {"quote_start": 4}
    assert str(record_id) in row.extraction_note

    merged, created_again, _before = _evidence_row(
        db_session,
        source.organization_id,
        evidence,
        {"basis": "full_text", "location": {"quote_end": 34}},
        uuid4(),
    )
    assert created_again is False
    assert merged.id == row.id
    db_session.flush()
    db_session.refresh(merged)
    assert merged.basis == "abstract"
    assert merged.location == {"quote_start": 4, "quote_end": 34}
    assert db_session.scalars(
        select(Evidence.id).where(
            Evidence.organization_id == source.organization_id,
            Evidence.source_id == source.id,
            Evidence.summary == QUOTE,
        )
    ).all() == [row.id]
