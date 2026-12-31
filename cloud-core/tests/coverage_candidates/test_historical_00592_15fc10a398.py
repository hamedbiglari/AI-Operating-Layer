from typing import cast

import pytest
from fastapi import HTTPException

from app.services.entity_service import _clean_aliases, _clean_name


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [
        ('  Cafe\u0301  ', 'Café'),
        ('\tÉlan\u00a0\n   Vital\u2003', 'Élan Vital'),
        ('A', 'A'),
    ],
)
def test_clean_name_normalizes_whitespace_and_unicode(raw: str, expected: str) -> None:
    cleaned = _clean_name(raw)

    assert cleaned == expected
    assert _clean_name(cleaned) == expected


@pytest.mark.parametrize('raw', ['', ' \t\r\n', '\u00a0\u2003'])
def test_clean_name_rejects_blank_names(raw: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        _clean_name(raw)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == 'Entity names cannot be blank'


def test_clean_aliases_distinguishes_missing_and_empty_aliases() -> None:
    assert _clean_aliases('Café', None) is None
    assert _clean_aliases('Café', []) == []


def test_clean_aliases_discards_blank_and_canonical_equivalents() -> None:
    assert _clean_aliases('  Cafe\u0301\t', ['', '\u00a0\t', ' CAFÉ ']) == []


def test_clean_aliases_preserves_first_spelling_and_order_without_mutating_input() -> None:
    aliases = ['Café', '  Nettle  ', 'nettle', '   ', 'Straße\t Nord', 'STRASSE NORD', 'E\u0301lan', 'élan']
    original = aliases.copy()

    assert _clean_aliases('  Cafe\u0301  ', aliases) == ['Nettle', 'Straße Nord', 'Élan']
    assert aliases == original


def test_clean_aliases_deduplicates_an_updated_name_and_aliases() -> None:
    assert _clean_aliases('New Name', [' new name ', 'Alt', 'alt']) == ['Alt']


def test_clean_aliases_ignores_non_strings_and_continues_processing() -> None:
    aliases: list[object] = ['  First\tAlias  ', None, 17, b'bytes', ['nested'], 'Second Alias', 'second alias']

    assert _clean_aliases('Canonical', cast(list[str], aliases)) == ['First Alias', 'Second Alias']
