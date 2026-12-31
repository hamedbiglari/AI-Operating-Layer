"""Regression tests for app.contracts.commerce.get_evidence_summaries."""

from types import SimpleNamespace
from uuid import uuid4

from app.contracts.commerce import (
    EvidenceStatus,
    ProductEvidenceSummary,
    VerificationStatus,
    get_evidence_summaries,
)


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)


class _RecordingSession:
    """Minimal Session double returning the exact rows the contract consumes."""

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)
        return _Result(self.rows)


class _NoQuerySession:
    def execute(self, statement):
        raise AssertionError("empty product_ids must not query the database")


def _link(product_id, status, claim="claim"):
    return SimpleNamespace(
        product_id=product_id,
        verification_status=status,
        claim=claim,
    )


def test_empty_product_ids_returns_empty_summary_without_querying():
    result = get_evidence_summaries(
        _NoQuerySession(),
        product_ids=[],
        organization_id=uuid4(),
    )

    assert result == {}


def test_pending_review_link_is_counted_in_pending_bucket():
    organization_id = uuid4()
    product_id = uuid4()
    session = _RecordingSession(
        [
            (
                _link(product_id, VerificationStatus.PENDING_REVIEW, "pending claim"),
                EvidenceStatus.VERIFIED,
            )
        ]
    )

    result = get_evidence_summaries(
        session,
        product_ids=[product_id],
        organization_id=organization_id,
    )

    summary = result[product_id]
    assert isinstance(summary, ProductEvidenceSummary)
    assert summary.product_id == product_id
    assert summary.pending_review == 1
    assert summary.verified == 0
    assert summary.unverified == 0
    assert summary.rejected == 0
    assert summary.verified_claims == []
    assert len(session.statements) == 1


def test_pending_review_link_with_rejected_evidence_is_rejected_not_pending():
    organization_id = uuid4()
    product_id = uuid4()
    session = _RecordingSession(
        [
            (
                _link(product_id, VerificationStatus.PENDING_REVIEW, "rejected evidence"),
                EvidenceStatus.REJECTED,
            )
        ]
    )

    summary = get_evidence_summaries(
        session,
        product_ids=[product_id],
        organization_id=organization_id,
    )[product_id]

    assert summary.rejected == 1
    assert summary.pending_review == 0
    assert summary.verified == 0
    assert summary.unverified == 0


def test_verified_link_and_verified_evidence_counts_verified_and_preserves_claim():
    organization_id = uuid4()
    product_id = uuid4()
    session = _RecordingSession(
        [
            (
                _link(product_id, VerificationStatus.VERIFIED, "supports antioxidant claim"),
                EvidenceStatus.VERIFIED,
            )
        ]
    )

    summary = get_evidence_summaries(
        session,
        product_ids=[product_id],
        organization_id=organization_id,
    )[product_id]

    assert summary.verified == 1
    assert summary.pending_review == 0
    assert summary.unverified == 0
    assert summary.rejected == 0
    assert summary.verified_claims == ["supports antioxidant claim"]


def test_verified_link_with_non_verified_evidence_is_counted_as_unverified():
    organization_id = uuid4()
    product_id = uuid4()
    session = _RecordingSession(
        [
            (
                _link(product_id, VerificationStatus.VERIFIED, "draft evidence"),
                EvidenceStatus.DRAFT,
            )
        ]
    )

    summary = get_evidence_summaries(
        session,
        product_ids=[product_id],
        organization_id=organization_id,
    )[product_id]

    assert summary.unverified == 1
    assert summary.verified == 0
    assert summary.pending_review == 0
    assert summary.rejected == 0
    assert summary.verified_claims == []


def test_requested_products_without_links_receive_zero_summaries():
    organization_id = uuid4()
    first_product_id = uuid4()
    second_product_id = uuid4()
    session = _RecordingSession([])

    result = get_evidence_summaries(
        session,
        product_ids=[first_product_id, second_product_id],
        organization_id=organization_id,
    )

    assert set(result) == {first_product_id, second_product_id}
    for product_id in (first_product_id, second_product_id):
        summary = result[product_id]
        assert summary.product_id == product_id
        assert summary.verified == 0
        assert summary.pending_review == 0
        assert summary.unverified == 0
        assert summary.rejected == 0
        assert summary.verified_claims == []
