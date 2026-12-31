import pytest
from fastapi import HTTPException

from app.services.federated_research_service import build_query, canonical_title


@pytest.mark.parametrize(
    ('mode', 'terms', 'boolean_query', 'outcome_terms', 'expected'),
    [
        ('single', [' ', ' Taranjabin ', 'ignored'], None, None, 'Taranjabin'),
        ('single', [' Persian manna '], None, None, '"Persian manna"'),
        ('exact', [' "Persian manna" ', '', 'Taranjabin'], None, None, '"Persian manna" AND "Taranjabin"'),
        ('multi', [' Taranjabin ', '', 'Persian manna'], None, None, '(Taranjabin OR "Persian manna")'),
        (
            'boolean',
            [],
            '  ("Persian manna" OR Taranjabin) AND laxative NOT rat  ',
            None,
            '("Persian manna" OR Taranjabin) AND laxative NOT rat',
        ),
        ('agent', ['Taranjabin', 'Persian manna'], None, ['laxative'], '(Taranjabin OR "Persian manna") AND (laxative)'),
        ('agent', ['Taranjabin', 'Persian manna'], None, None, '(Taranjabin OR "Persian manna")'),
        ('agent', ['Taranjabin', 'Persian manna'], None, [], '(Taranjabin OR "Persian manna")'),
    ],
    ids=['single', 'single-phrase', 'exact', 'multi', 'boolean', 'agent-with-outcomes', 'agent-without-outcomes', 'agent-empty-outcomes'],
)
def test_build_query_formats_search_terms(mode, terms, boolean_query, outcome_terms, expected):
    assert build_query(mode, terms, boolean_query, outcome_terms) == expected


@pytest.mark.parametrize('mode', ['single', 'exact', 'multi', 'agent'])
def test_build_query_rejects_whitespace_only_keywords(mode):
    with pytest.raises(HTTPException) as exc_info:
        build_query(mode, ['', '  ', '\t\n'])

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == 'At least one keyword is required.'


def test_build_query_rejects_unknown_mode_with_valid_keywords():
    with pytest.raises(HTTPException) as exc_info:
        build_query('unsupported', ['Taranjabin'])

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == 'mode must be single, multi, exact, boolean or agent'


def test_build_query_rejects_missing_boolean_expression():
    with pytest.raises(HTTPException) as exc_info:
        build_query('boolean', ['Taranjabin'])

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == 'Query must be 1\u20131000 characters.'


@pytest.mark.parametrize(
    ('title', 'expected'),
    [
        ('  \u00c9tude:  Mannitol\u2014A Trial, 2024! ', 'etude mannitola trial 2024'),
        (None, None),
        ('', None),
        (' !? ', None),
    ],
)
def test_canonical_title_normalizes_or_returns_no_key(title, expected):
    assert canonical_title(title) == expected
