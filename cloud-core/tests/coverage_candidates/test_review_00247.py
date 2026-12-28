'''Regression tests for the ingestion text chunker.'''

import pytest

from app.services.chunking import chunk_text


@pytest.mark.parametrize('content', ['', ' \t\r\n\n ', '\u2003\n'])
def test_chunk_text_returns_no_chunks_for_blank_input(content: str) -> None:
    assert chunk_text(content) == []


def test_chunk_text_preserves_internal_spacing_at_exact_target() -> None:
    text = 'One.\n\nTwo!'

    assert chunk_text(f' \t{text}\n ', target_chars=len(text)) == [text]


@pytest.mark.parametrize('punctuation', ['.', '!', '?', '\u061f'])
@pytest.mark.parametrize('sentence_gap', [' ', '\t', '\n'])
@pytest.mark.parametrize('overlap_chars', [0, 2])
def test_chunk_text_splits_long_paragraph_and_preserves_character_overlap(
    punctuation: str, sentence_gap: str, overlap_chars: int
) -> None:
    first_sentence = f'One{punctuation}'
    content = f' \n{first_sentence}{sentence_gap}Two!\n \t\nEnd. \t'
    expected = (
        [first_sentence, 'Two!', 'End.']
        if overlap_chars == 0
        else [first_sentence, f'e{punctuation} Two!', 'o! End.']
    )

    assert chunk_text(content, target_chars=8, overlap_chars=overlap_chars) == expected


def test_chunk_text_keeps_short_paragraph_together() -> None:
    assert chunk_text('Hi\n\nGo. Do.', target_chars=7, overlap_chars=0) == [
        'Hi',
        'Go. Do.',
    ]


def test_chunk_text_preserves_an_oversized_sentence_without_a_break() -> None:
    sentence = 'abcdefghijk'

    assert chunk_text(sentence, target_chars=4, overlap_chars=2) == [sentence]


@pytest.mark.parametrize('separator', ['\n\n', '\r\n \t\r\n', '\n\u2003\n\n'])
def test_chunk_text_combines_paragraphs_at_the_target_length(separator: str) -> None:
    content = separator.join(('Hi', 'Go.', 'Done.'))

    assert chunk_text(content, target_chars=6, overlap_chars=0) == [
        'Hi Go.',
        'Done.',
    ]


@pytest.mark.parametrize('separator', ['\n\n\n', '\r\n\r\n\r\n', '\n \n\t\n'])
def test_chunk_text_collapses_repeated_blank_lines_without_empty_chunks(
    separator: str,
) -> None:
    content = f'First.{separator}Second.'

    assert chunk_text(content, target_chars=7, overlap_chars=0) == [
        'First.',
        'Second.',
    ]


def test_chunk_text_appends_final_chunk_after_flushing_multiple_groups() -> None:
    content = 'aa. bb. cc. dd.'

    assert chunk_text(content, target_chars=7, overlap_chars=0) == [
        'aa. bb.',
        'cc. dd.',
    ]


def test_chunk_text_appends_final_overlapping_chunk_after_flush() -> None:
    content = 'aa. bb. cc.'

    assert chunk_text(content, target_chars=7, overlap_chars=2) == [
        'aa. bb.',
        'b. cc.',
    ]


def test_chunk_text_splits_long_paragraphs_after_short_paragraph_units() -> None:
    content = 'Short paragraph.\n\nFirst sentence. Second sentence.'

    assert chunk_text(content, target_chars=20, overlap_chars=0) == [
        'Short paragraph.',
        'First sentence.',
        'Second sentence.',
    ]


def test_chunk_text_uses_entire_previous_chunk_when_overlap_exceeds_its_length() -> None:
    content = 'aa. bb. cc.'

    assert chunk_text(content, target_chars=7, overlap_chars=10) == [
        'aa. bb.',
        'aa. bb. cc.',
    ]


@pytest.mark.parametrize('separator', ['\n\u00a0\n', '\n\u2003\n'])
def test_chunk_text_treats_unicode_whitespace_blank_lines_as_paragraph_separators(
    separator: str,
) -> None:
    content = f'First.{separator}Second.'

    assert chunk_text(content, target_chars=7, overlap_chars=0) == [
        'First.',
        'Second.',
    ]


@pytest.mark.parametrize(
    'separator',
    ['\n\n\n\n', '\r\n\r\n\r\n\r\n', '\n \t\n \n\t\n'],
)
def test_chunk_text_never_emits_empty_chunks_for_long_blank_separator_runs(
    separator: str,
) -> None:
    content = f'First.{separator}Second.'

    assert chunk_text(content, target_chars=7, overlap_chars=0) == [
        'First.',
        'Second.',
    ]


def test_chunk_text_does_not_emit_blank_sentence_units() -> None:
    content = 'First.   Second.'

    assert chunk_text(content, target_chars=7, overlap_chars=0) == [
        'First.',
        'Second.',
    ]
