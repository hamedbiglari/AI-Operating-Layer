import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from app.ingestion import extractors


PDF_PATH = Path('inputs') / 'tables.pdf'
TEXT_STRATEGY = {'vertical_strategy': 'text', 'horizontal_strategy': 'text'}


@pytest.fixture
def open_pdf(monkeypatch):
    pdf_open = Mock()
    document = MagicMock()
    pdf_open.return_value = document
    monkeypatch.setitem(sys.modules, 'pdfplumber', SimpleNamespace(open=pdf_open))

    def set_pages(*pages):
        document.__enter__.return_value = SimpleNamespace(pages=list(pages))
        return pdf_open, document

    return set_pages


@pytest.fixture
def tesseract_process(monkeypatch):
    which = Mock(return_value='mock-tesseract')
    run = Mock()
    monkeypatch.setattr(extractors.shutil, 'which', which)
    monkeypatch.setattr(extractors.subprocess, 'run', run)
    return which, run


@pytest.mark.parametrize('raw', [[], [[]], [[None, ''], ['  ', '\t\n']]])
def test_clean_table_returns_empty_headers_and_rows_for_spacers(raw):
    assert extractors._clean_table(raw) == ([], [])


def test_clean_table_uses_first_nonblank_row_and_preserves_empty_cells():
    raw = [[None, ' '], [' Name ', ' Status '], ['', ''], [' Ada ', None],
           ['\t', None], [' Lin ', ' Active ']]

    assert extractors._clean_table(raw) == (
        ['Name', 'Status'], [['Ada', ''], ['Lin', 'Active']]
    )
    assert raw[3] == [' Ada ', None]


def test_extract_pdf_tables_reports_missing_optional_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, 'pdfplumber', None)

    assert extractors.extract_pdf_tables(PDF_PATH) == (
        [], ['pdfplumber unavailable; PDF tables not extracted']
    )


def test_extract_pdf_tables_uses_text_fallback_and_ignores_blank_candidates(open_pdf):
    ruled = Mock()
    ruled.extract_tables.return_value = [[[' Item ', 'Count'], [' A|B ', ' 2 ']]]
    unruled = Mock()
    unruled.extract_tables.side_effect = [
        [],
        [[[None, '  '], ['', '\t']], [[' Name ', 'Notes'], [' Ada ', 'one\ntwo']]],
    ]
    pdf_open, document = open_pdf(ruled, unruled)

    tables, notes = extractors.extract_pdf_tables(PDF_PATH)

    assert notes == []
    assert tables == [
        extractors.ExtractedTable(
            page_number=1, row_count=1, column_count=2, headers=['Item', 'Count'],
            rows=[['A|B', '2']], markdown='| Item | Count |\n| --- | --- |\n| A\\|B | 2 |',
            strategy='lines', confidence=0.9,
        ),
        extractors.ExtractedTable(
            page_number=2, row_count=1, column_count=2, headers=['Name', 'Notes'],
            rows=[['Ada', 'one\ntwo']],
            markdown='| Name | Notes |\n| --- | --- |\n| Ada | one two |',
            strategy='text', confidence=0.6,
        ),
    ]
    pdf_open.assert_called_once_with(str(PDF_PATH))
    document.__exit__.assert_called_once_with(None, None, None)
    ruled.extract_tables.assert_called_once_with()
    assert len(unruled.extract_tables.call_args_list) == 2
    assert unruled.extract_tables.call_args_list[0] == ((), {})
    unruled.extract_tables.assert_called_with(TEXT_STRATEGY)


@pytest.mark.parametrize('has_extra_table', [False, True])
def test_extract_pdf_tables_reports_truncation_only_on_extra_candidate(open_pdf, has_extra_table):
    page = Mock()
    raw_tables = [[['ID'], [str(index)]] for index in range(extractors.MAX_TABLES)]
    if has_extra_table:
        raw_tables.append([['ID'], ['overflow']])
    page.extract_tables.return_value = raw_tables
    _, document = open_pdf(page)

    tables, notes = extractors.extract_pdf_tables(PDF_PATH)

    assert [table.rows for table in tables] == [
        [[str(index)]] for index in range(extractors.MAX_TABLES)
    ]
    expected_notes = []
    if has_extra_table:
        expected_notes = [f'table cap {extractors.MAX_TABLES} reached; extraction truncated']
    assert notes == expected_notes
    document.__exit__.assert_called_once_with(None, None, None)


def test_extract_pdf_tables_does_not_visit_pages_beyond_the_limit(open_pdf):
    empty = Mock()
    empty.extract_tables.return_value = []
    last_allowed = Mock()
    last_allowed.extract_tables.return_value = [[['Header only']]]
    extra = Mock()
    open_pdf(*([empty] * (extractors.MAX_PAGES - 1)), last_allowed, extra)

    tables, notes = extractors.extract_pdf_tables(PDF_PATH)

    assert notes == []
    assert len(tables) == 1
    assert tables[0].page_number == extractors.MAX_PAGES
    assert tables[0].headers == ['Header only']
    assert tables[0].row_count == 0
    assert tables[0].rows == []
    extra.extract_tables.assert_not_called()


def test_extract_pdf_tables_preserves_earlier_results_when_a_page_fails(open_pdf):
    first = Mock()
    first.extract_tables.return_value = [[['ID'], ['kept']]]
    broken = Mock()
    broken.extract_tables.side_effect = ValueError('invalid page')
    later = Mock()
    _, document = open_pdf(first, broken, later)

    tables, notes = extractors.extract_pdf_tables(PDF_PATH)

    assert [(table.page_number, table.headers, table.rows) for table in tables] == [
        (1, ['ID'], [['kept']])
    ]
    assert notes == ['table extraction failed: ValueError: invalid page']
    later.extract_tables.assert_not_called()
    document.__exit__.assert_called_once()


def test_tesseract_version_returns_none_without_starting_a_missing_binary(tesseract_process):
    which, run = tesseract_process
    which.return_value = None

    assert extractors.tesseract_version() is None
    which.assert_called_once_with('tesseract')
    run.assert_not_called()


@pytest.mark.parametrize(
    ('stdout', 'expected'),
    [('  tesseract 5.3.0  \r\n leptonica-1.82.0\r\n', 'tesseract 5.3.0'),
     ('', 'unknown')],
)
def test_tesseract_version_reads_the_first_stdout_line(tesseract_process, stdout, expected):
    which, run = tesseract_process
    run.return_value = subprocess.CompletedProcess(
        ['tesseract', '--version'], 0, stdout=stdout, stderr='diagnostic output'
    )

    assert extractors.tesseract_version() == expected
    which.assert_called_once_with('tesseract')
    run.assert_called_once_with(['tesseract', '--version'], capture_output=True, text=True, timeout=10)


def test_tesseract_version_returns_none_on_timeout(tesseract_process):
    _, run = tesseract_process
    run.side_effect = subprocess.TimeoutExpired(['tesseract', '--version'], 10)

    assert extractors.tesseract_version() is None
    run.assert_called_once_with(['tesseract', '--version'], capture_output=True, text=True, timeout=10)
