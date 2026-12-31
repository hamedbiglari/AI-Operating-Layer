import pytest
from fastapi import HTTPException

from app.services.federated_research_service import canonical_title, validate_boolean


@pytest.mark.parametrize(
    "query",
    [
        pytest.param("", id="empty"),
        pytest.param(" \t\n ", id="whitespace-only"),
        pytest.param("x" * 1001, id="one-over-limit"),
    ],
)
def test_validate_boolean_rejects_invalid_trimmed_length(query):
    with pytest.raises(HTTPException) as exc_info:
        validate_boolean(query)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Query must be 1\u20131000 characters."


@pytest.mark.parametrize(
    "query",
    [
        pytest.param("mannitol)", id="unmatched-closing-parenthesis"),
        pytest.param("(mannitol OR placebo))", id="extra-close-after-group"),
        pytest.param("mannitol) OR (placebo", id="equal-counts-in-wrong-order"),
    ],
)
def test_validate_boolean_rejects_closing_parenthesis_without_open_group(query):
    with pytest.raises(HTTPException) as exc_info:
        validate_boolean(query)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Unbalanced parentheses in query."


@pytest.mark.parametrize("operator", ["AND", "OR"])
@pytest.mark.parametrize(
    "prefix, suffix",
    [
        pytest.param("", "", id="start-of-query"),
        pytest.param("(", ")", id="start-of-group"),
        pytest.param("mannitol AND ", "", id="after-operator"),
    ],
)
def test_validate_boolean_requires_term_before_binary_operator(operator, prefix, suffix):
    with pytest.raises(HTTPException) as exc_info:
        validate_boolean(f"{prefix}{operator} placebo{suffix}")

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == f"Operator {operator} is missing a term before it."


@pytest.mark.parametrize(
    "query",
    [
        pytest.param("x", id="minimum-length"),
        pytest.param("x" * 1000, id="maximum-length"),
        pytest.param("mannitol AND placebo", id="and-between-terms"),
        pytest.param("(mannitol OR placebo)", id="or-between-terms"),
        pytest.param('NOT ("clinical trial" OR placebo)', id="leading-not"),
        pytest.param("mannitol AND NOT placebo", id="not-after-and"),
    ],
)
def test_validate_boolean_returns_valid_query_with_outer_whitespace_removed(query):
    assert validate_boolean(f" \t{query}\n ") == query


@pytest.mark.parametrize(
    "title, expected",
    [
        (None, None),
        ("", None),
        (" \t!!! ", None),
        ("  \u00c9tude:  Mannitol\u2014A Trial, 2024! ", "etude mannitola trial 2024"),
    ],
)
def test_canonical_title_normalizes_or_returns_no_key(title, expected):
    assert canonical_title(title) == expected
