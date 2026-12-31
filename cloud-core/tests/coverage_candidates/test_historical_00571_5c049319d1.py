from types import SimpleNamespace
from uuid import UUID

from app.services.chat_service import _primary_evidence, citation_out


def test_primary_evidence_returns_none_when_empty():
    assert _primary_evidence(SimpleNamespace(evidence=[])) is None


def test_primary_evidence_prefers_verified_evidence():
    unverified = {"status": "unverified", "directness": "direct", "evidence_strength": "high"}
    verified = {"status": "verified", "directness": "indirect", "evidence_strength": "low"}

    assert _primary_evidence(SimpleNamespace(evidence=[unverified, verified])) is verified


def test_primary_evidence_prefers_direct_then_stronger_within_status():
    indirect_strong = {"status": "verified", "directness": "indirect", "evidence_strength": "high"}
    direct_weak = {"status": "verified", "directness": "direct", "evidence_strength": "low"}

    assert _primary_evidence(SimpleNamespace(evidence=[indirect_strong, direct_weak])) is direct_weak

    medium = {"status": "verified", "directness": "direct", "evidence_strength": "medium"}
    strong = {"status": "verified", "directness": "direct", "evidence_strength": "high"}
    assert _primary_evidence(SimpleNamespace(evidence=[medium, strong])) is strong


def test_primary_evidence_uses_input_order_for_equal_rank():
    first = {"status": "verified", "directness": "direct", "evidence_strength": "high", "tag": "first"}
    second = {"status": "verified", "directness": "direct", "evidence_strength": "high", "tag": "second"}

    assert _primary_evidence(SimpleNamespace(evidence=[first, second])) is first


def test_citation_out_converts_optional_ids_and_preserves_fields():
    claim_id = UUID("00000000-0000-0000-0000-000000000001")
    evidence_id = UUID("00000000-0000-0000-0000-000000000002")
    source_id = UUID("00000000-0000-0000-0000-000000000003")
    citation = SimpleNamespace(
        ordinal=4,
        claim_id=claim_id,
        evidence_id=evidence_id,
        source_id=source_id,
        directness="direct",
        page_number=12,
        contested=True,
        claim_text="The observed claim.",
        location={"excerpt": "Relevant passage"},
    )

    assert citation_out(citation) == {
        "ordinal": 4,
        "claim_id": str(claim_id),
        "evidence_id": str(evidence_id),
        "source_id": str(source_id),
        "directness": "direct",
        "page_number": 12,
        "contested": True,
        "claim_text": "The observed claim.",
        "location": {"excerpt": "Relevant passage"},
    }


def test_citation_out_returns_none_for_absent_ids():
    citation = SimpleNamespace(
        ordinal=0,
        claim_id=None,
        evidence_id=None,
        source_id=None,
        directness=None,
        page_number=None,
        contested=False,
        claim_text="",
        location=None,
    )

    result = citation_out(citation)

    assert result["claim_id"] is None
    assert result["evidence_id"] is None
    assert result["source_id"] is None
    assert result["location"] is None
