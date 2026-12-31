import pytest

from app.services.workspace_service import parse


NOTE = "Proposed from the words typed. Check the intent and the scope before running."


@pytest.mark.parametrize(
    "text, expected_intent",
    [
        ("", "unknown"),
        ("ordinary wording without a recognized request", "unknown"),
        ("Find human studies after 2015 on page 12 about mannitol safety", "evidence_research"),
        ("ادعاهای صفحه ۳۷ را نشان بده", "claims_from_page"),
    ],
)
def test_parse_returns_proposed_intent_and_note(text, expected_intent):
    result = parse(text)

    assert result["intent"] == expected_intent
    assert isinstance(result["hints"], dict)
    assert result["note"] == NOTE


def test_parse_unknown_text_keeps_its_term_hint():
    assert parse("hello") == {
        "intent": "unknown",
        "hints": {"terms": ["hello"]},
        "note": NOTE,
    }


@pytest.mark.parametrize("text, expected_page", [("see page 12", 12), ("صفحه ۳۷", 37)])
def test_parse_normalizes_page_digits(text, expected_page):
    assert parse(text)["hints"]["page"] == expected_page


def test_parse_extracts_year_and_population():
    hints = parse("Research human studies since 2001")["hints"]

    assert hints["published_after"] == 2001
    assert hints["population"] == "human"


@pytest.mark.parametrize(
    "text, expected",
    [("direct evidence", "direct"), ("indirect evidence", None), ("DIRECT evidence", "direct")],
)
def test_parse_marks_only_standalone_direct_evidence(text, expected):
    hints = parse(text)["hints"]

    if expected is None:
        assert "directness" not in hints
    else:
        assert hints["directness"] == expected


def test_parse_deduplicates_lowercase_terms_and_caps_them_at_eight():
    # "eta" has only three letters and is excluded by the parser's four-letter token rule.
    hints = parse("Alpha beta gamma delta epsilon zeta etaa theta iota alpha")["hints"]

    assert hints["terms"] == [
        "alpha", "beta", "gamma", "delta", "epsilon", "zeta", "etaa", "theta"
    ]
    assert len(hints["terms"]) == 8
    assert "iota" not in hints["terms"]


def test_parse_preserves_first_occurrence_when_duplicates_precede_the_limit():
    hints = parse("Alpha beta alpha gamma delta epsilon zeta etaa theta iota")["hints"]

    assert hints["terms"] == [
        "alpha", "beta", "gamma", "delta", "epsilon", "zeta", "etaa", "theta"
    ]
