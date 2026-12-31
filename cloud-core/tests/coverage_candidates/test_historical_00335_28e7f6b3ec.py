from uuid import UUID

import pytest

from app.models.entity import Entity
from app.services.knowledge_reconciliation_service import (
    _entity_resolution_suggestions,
    _normalized_with_offsets,
    _quote_span,
)


@pytest.mark.parametrize(
    ('text', 'quote'),
    [
        (None, 'quote'),
        ('', 'quote'),
        ('some text', ''),
        ('some text', 'missing'),
        ('some text', '\t\n'),
        (' \t ', 'quote'),
    ],
)
def test_quote_span_returns_none_without_a_match(text, quote):
    assert _quote_span(text, quote) is None


def test_quote_span_prefers_first_exact_match_over_earlier_normalized_match():
    text = 'alpha ALPHA ALPHA'

    assert _quote_span(text, 'ALPHA') == {
        'start_char': 6,
        'end_char': 11,
        'match_mode': 'exact',
    }


def test_quote_span_maps_normalized_unicode_and_whitespace_to_source():
    source_text = 'prefix Cafe\u0301  text suffix'

    span = _quote_span(source_text, 'CAFÉ text')

    assert span == {
        'start_char': 7,
        'end_char': 18,
        'match_mode': 'normalized_case_whitespace_nfc',
    }
    assert source_text[span['start_char']:span['end_char']] == 'Cafe\u0301  text'


def test_quote_span_includes_whole_source_character_for_casefold_expansion():
    assert _quote_span('xßy', 'SS') == {
        'start_char': 1,
        'end_char': 2,
        'match_mode': 'normalized_case_whitespace_nfc',
    }


@pytest.mark.parametrize(
    ('text', 'normalized', 'offsets'),
    [
        ('', '', []),
        ('\t \u00a0\n', '', []),
        ('\tA', 'a', [(1, 2)]),
        ('A\n', 'a', [(0, 1)]),
        ('A\t\nB', 'a b', [(0, 1), (1, 3), (3, 4)]),
        ('\tA\r\n\u00a0B ', 'a b', [(1, 2), (2, 5), (5, 6)]),
        ('e\u0301ß', 'éss', [(0, 2), (2, 3), (2, 3)]),
        ('ß', 'ss', [(0, 1), (0, 1)]),
    ],
)
def test_normalized_with_offsets_maps_each_output_character(text, normalized, offsets):
    assert _normalized_with_offsets(text) == (normalized, offsets)


def make_entity(number, name, aliases=None):
    return Entity(
        id=UUID(int=number),
        canonical_name=name,
        entity_type='compound',
        aliases=aliases,
    )


@pytest.mark.parametrize(('raw_name', 'canonical_name'), [(' \t ABC \n', 'ABCD'), (' \t ', 'ABCD')])
def test_entity_suggestions_reject_short_normalized_names(raw_name, canonical_name):
    assert _entity_resolution_suggestions(raw_name, [make_entity(1, canonical_name)]) == []


def test_entity_suggestions_accept_four_character_normalized_name():
    candidate = make_entity(1, 'ABCDE')

    assert _entity_resolution_suggestions(' \tABCD ', [candidate]) == [
        {
            'entity_id': str(candidate.id),
            'canonical_name': 'ABCDE',
            'entity_type': 'compound',
            'matched_name': 'ABCDE',
            'similarity': 0.889,
            'match_reason': 'normalized_name_similarity',
        }
    ]


def test_entity_suggestions_ignore_blank_and_exact_labels_and_use_near_alias():
    exact = make_entity(1, '  MANNITOL  ', ['\t', None, 42])
    blank = make_entity(2, ' \t ', [' MANNITOL '])
    unrelated = make_entity(3, 'Glucose')
    near = make_entity(4, 'Reference compound', [' ', None, 'MANNITOL', '  Mannito  '])

    assert _entity_resolution_suggestions('mannitol', [exact, blank, unrelated, near]) == [
        {
            'entity_id': str(near.id),
            'canonical_name': 'Reference compound',
            'entity_type': 'compound',
            'matched_name': '  Mannito  ',
            'similarity': 0.933,
            'match_reason': 'normalized_name_similarity',
        }
    ]
    assert near.canonical_name == 'Reference compound'
    assert near.aliases == [' ', None, 'MANNITOL', '  Mannito  ']


@pytest.mark.parametrize(
    ('raw_name', 'canonical_name', 'expected_score'),
    [('Toranjebi', 'Toranjebin', 0.947), ('Mannito', 'Mannitol', 0.933)],
)
def test_entity_suggestions_keep_near_canonical_matches(raw_name, canonical_name, expected_score):
    candidate = make_entity(1, canonical_name)

    assert _entity_resolution_suggestions(raw_name, [candidate]) == [
        {
            'entity_id': str(candidate.id),
            'canonical_name': canonical_name,
            'entity_type': 'compound',
            'matched_name': canonical_name,
            'similarity': expected_score,
            'match_reason': 'normalized_name_similarity',
        }
    ]


def test_entity_suggestions_rank_by_score_then_name_then_id_and_cap_results():
    best = make_entity(6, 'Zulu', ['Mannitox', 'Mannito'])
    alpha_first = make_entity(1, 'alpha', ['Mannitox'])
    alpha_second = make_entity(2, 'ALPHA', ['Mannitox'])
    bravo = make_entity(3, 'Bravo', ['Mannitox'])
    charlie = make_entity(4, 'Charlie', ['Mannitox'])
    delta = make_entity(5, 'Delta', ['Mannitox'])
    below_threshold = make_entity(7, 'Aardvark', ['Mannitxx'])

    suggestions = _entity_resolution_suggestions(
        'Mannitol', [delta, alpha_second, charlie, below_threshold, bravo, alpha_first, best]
    )

    assert [item['entity_id'] for item in suggestions] == [
        str(entity.id) for entity in [best, alpha_first, alpha_second, bravo, charlie]
    ]
    assert [item['matched_name'] for item in suggestions] == ['Mannito'] + ['Mannitox'] * 4
    assert [item['similarity'] for item in suggestions] == [0.933] + [0.875] * 4
    assert all('_sort_similarity' not in item for item in suggestions)
    assert _entity_resolution_suggestions('Mannitol', [below_threshold]) == []
