"""Unit tests for publication integrity status vocabulary and restricted-use policy.

These are pure-Python tests: they exercise the deterministic classification
helpers in app.models.publication_integrity without a database. They cover the
master prompt section 20.4 vocabulary and section 20.6 restricted-use rules.
"""
import pytest

from app.models.publication_integrity import (
    ALL_INTEGRITY_STATUSES,
    METHODOLOGY_INVALIDATING_REASONS,
    METHODOLOGY_SECTIONS,
    RESTRICTED_USE_SECTIONS,
    REVIEW_REQUIRED_STATUSES,
    PublicationIntegrityStatus as S,
    RETRACTED_STATUSES,
    SCIENTIFIC_EVIDENCE_ELIGIBLE_STATUSES,
    is_evidence_eligible,
    is_retracted,
    requires_review,
    restricted_use_decision,
)


def test_only_not_retracted_is_evidence_eligible():
    assert SCIENTIFIC_EVIDENCE_ELIGIBLE_STATUSES == frozenset({S.NOT_RETRACTED})
    assert is_evidence_eligible(S.NOT_RETRACTED) is True
    for status in S:
        if status is not S.NOT_RETRACTED:
            assert is_evidence_eligible(status) is False, status


def test_retracted_family_invalidates_reported_findings():
    assert RETRACTED_STATUSES == frozenset({S.RETRACTED, S.PARTIALLY_RETRACTED, S.WITHDRAWN})
    for status in (S.RETRACTED, S.PARTIALLY_RETRACTED, S.WITHDRAWN):
        assert is_retracted(status) is True
    for status in (S.NOT_RETRACTED, S.CORRECTED, S.EXPRESSION_OF_CONCERN, S.STATUS_UNKNOWN):
        assert is_retracted(status) is False


@pytest.mark.parametrize("status", [
    S.EXPRESSION_OF_CONCERN, S.CORRECTED, S.STATUS_UNKNOWN,
    S.VERIFICATION_FAILED, S.MANUAL_REVIEW_REQUIRED, S.VERIFICATION_PENDING,
])
def test_unverified_statuses_require_review(status):
    assert requires_review(status) is True


def test_not_retracted_does_not_require_review():
    assert requires_review(S.NOT_RETRACTED) is False


def test_restricted_use_only_for_retracted_publications():
    decision = restricted_use_decision(
        S.NOT_RETRACTED, section="introduction", retraction_reason=None)
    assert decision.contextual_use is False and decision.methodological_use is False
    assert decision.reason == "not_a_retracted_publication"


def test_restricted_use_blocked_when_section_boundary_unidentified():
    decision = restricted_use_decision(S.RETRACTED, section=None, retraction_reason=None)
    assert decision.contextual_use is False and decision.methodological_use is False
    assert decision.reason == "section_boundary_unidentified"


def test_restricted_use_blocked_for_results_section():
    decision = restricted_use_decision(
        S.RETRACTED, section="results", retraction_reason="unreliable results")
    assert decision.contextual_use is False and decision.methodological_use is False
    assert decision.reason == "section_not_permitted_for_restricted_use"


def test_problem_statement_contextual_use_permitted_for_retracted():
    decision = restricted_use_decision(
        S.RETRACTED, section="problem_statement", retraction_reason="unreliable results")
    assert decision.contextual_use is True
    assert decision.methodological_use is False
    assert decision.reason == "contextual_use_permitted"


def test_methodology_use_blocked_when_retraction_reason_invalidates_methods():
    decision = restricted_use_decision(
        S.RETRACTED, section="materials_and_methods", retraction_reason="unreliable_methods")
    assert decision.contextual_use is True
    assert decision.methodological_use is False
    assert decision.reason == "methodology_invalidated_by_retraction_reason"


def test_methodology_use_requires_review_when_reason_unknown():
    decision = restricted_use_decision(
        S.RETRACTED, section="materials_and_methods", retraction_reason=None)
    assert decision.contextual_use is True
    assert decision.methodological_use is False
    assert decision.reason == "methodology_use_requires_review_unknown_reason"


def test_methodology_use_permitted_after_reason_review():
    decision = restricted_use_decision(
        S.RETRACTED, section="materials_and_methods", retraction_reason="unreliable results")
    assert decision.contextual_use is True
    assert decision.methodological_use is True
    assert decision.reason == "methodology_permitted_after_reason_review"


def test_partially_retracted_is_treated_as_retracted_family():
    decision = restricted_use_decision(
        S.PARTIALLY_RETRACTED, section="introduction", retraction_reason=None)
    assert decision.contextual_use is True
    assert decision.methodological_use is False


# --- Section 20.12 regression matrix -----------------------------------------


def test_every_integrity_status_is_classified_exactly_once():
    eligible = set(SCIENTIFIC_EVIDENCE_ELIGIBLE_STATUSES)
    retracted = set(RETRACTED_STATUSES)
    review = set(REVIEW_REQUIRED_STATUSES)
    assert eligible.isdisjoint(retracted) and eligible.isdisjoint(review) and retracted.isdisjoint(review)
    assert eligible | retracted | review == {S(value) for value in ALL_INTEGRITY_STATUSES}
    for status in S:
        assert is_evidence_eligible(status) == (status in eligible)
        assert is_retracted(status) == (status in retracted)
        assert requires_review(status) == (status in review)


@pytest.mark.parametrize("status", [S.RETRACTED, S.PARTIALLY_RETRACTED, S.WITHDRAWN])
@pytest.mark.parametrize("section", sorted(RESTRICTED_USE_SECTIONS))
def test_restricted_use_matrix_for_every_permitted_section(status, section):
    decision = restricted_use_decision(status, section=section, retraction_reason="unreliable results")
    assert decision.contextual_use is True
    assert decision.methodological_use is (section in METHODOLOGY_SECTIONS)
    assert is_evidence_eligible(status) is False


@pytest.mark.parametrize("reason", sorted(METHODOLOGY_INVALIDATING_REASONS))
def test_methodology_use_blocked_for_every_invalidating_reason(reason):
    for section in METHODOLOGY_SECTIONS:
        decision = restricted_use_decision(S.RETRACTED, section=section, retraction_reason=reason)
        assert decision.contextual_use is True
        assert decision.methodological_use is False
        assert decision.reason == "methodology_invalidated_by_retraction_reason"


@pytest.mark.parametrize("status", [s for s in S if s not in RETRACTED_STATUSES])
def test_restricted_use_denied_for_every_non_retracted_status(status):
    for section in sorted(RESTRICTED_USE_SECTIONS):
        decision = restricted_use_decision(status, section=section, retraction_reason="unreliable results")
        assert decision.contextual_use is False
        assert decision.methodological_use is False
        assert decision.reason == "not_a_retracted_publication"


@pytest.mark.parametrize("section", ["results", "discussion", "conclusions", "figures", "tables", "abstract"])
def test_restricted_use_denied_for_result_and_other_sections(section):
    decision = restricted_use_decision(S.RETRACTED, section=section, retraction_reason="unreliable results")
    assert decision.contextual_use is False
    assert decision.methodological_use is False
    assert decision.reason == "section_not_permitted_for_restricted_use"
