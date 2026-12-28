import pytest

from app.services.knowledge_schema_service import _derive_status


def _counts(*, claims=0, evidence=0, approved=0, reviewed=0, conflicts=0):
    return {
        "claims": claims,
        "evidence": evidence,
        "approved": approved,
        "reviewed": reviewed,
        "conflicts": conflicts,
    }


@pytest.mark.parametrize(
    "status",
    ["not_applicable", "field_research", "experiment_required", "user_input", "outdated"],
)
def test_manual_status_is_preserved_even_when_claims_conflict(status):
    counts = _counts(claims=2, evidence=2, approved=2, reviewed=2, conflicts=1)

    assert _derive_status(counts, status) == status


def test_conflicts_take_precedence_over_other_automatic_rules():
    assert _derive_status(_counts(claims=1, conflicts=1), "new") == "conflicting"


@pytest.mark.parametrize("current", ["needs_research", "processing", "new", "error"])
def test_empty_section_moves_supported_initial_statuses_to_needs_research(current):
    assert _derive_status(_counts(), current) == "needs_research"


def test_empty_section_preserves_status_outside_research_states():
    assert _derive_status(_counts(), "documented") == "documented"


def test_claims_without_evidence_are_partial():
    assert _derive_status(_counts(claims=1), "new") == "partial"


def test_fully_approved_and_reviewed_claims_are_verified():
    counts = _counts(claims=2, evidence=3, approved=2, reviewed=2)

    assert _derive_status(counts, "new") == "verified"


def test_incomplete_approval_or_review_does_not_mark_section_verified():
    counts = _counts(claims=2, evidence=2, approved=2, reviewed=1)

    assert _derive_status(counts, "new") == "documented"


def test_any_approved_claim_with_evidence_marks_section_documented():
    counts = _counts(claims=3, evidence=1, approved=1, reviewed=0)

    assert _derive_status(counts, "new") == "documented"


def test_evidence_without_approved_claims_is_partial():
    counts = _counts(claims=2, evidence=1)

    assert _derive_status(counts, "new") == "partial"
