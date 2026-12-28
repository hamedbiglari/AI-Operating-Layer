import io
import json
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from openpyxl import Workbook

from app.services.keyword_service import _int_or_none, rows_from_upload


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        (None, None),
        ('', None),
        ('  ', None),
        ('unknown', None),
        ('1.5', None),
        (1.0, None),
        (' , ', None),
        (0, 0),
        (42, 42),
        ('  -1,234  ', -1234),
        ('+002', 2),
    ],
)
def test_int_or_none_converts_integer_text_and_handles_invalid_values(value, expected):
    result = _int_or_none(value)

    if expected is None:
        assert result is None
    else:
        assert type(result) is int
        assert result == expected


def test_plain_text_accepts_exact_byte_limit_and_preserves_lines():
    first_line = 'é' * 999_996
    data = ('\ufeff' + first_line + '\r\n\n x').encode('utf-8')
    assert len(data) == 2_000_000

    assert rows_from_upload('', data) == [
        {'keyword': first_line},
        {'keyword': ''},
        {'keyword': ' x'},
    ]


def test_oversized_upload_is_rejected_before_parsing():
    with pytest.raises(HTTPException) as error:
        rows_from_upload('keywords.json', b'\xff' * 2_000_001)

    assert error.value.status_code == 413
    assert error.value.detail == 'File larger than 2 MB'


def test_csv_normalizes_headers_and_preserves_quoted_fields():
    data = '\ufeff Query , VoLuMe\r\n"red, blue","1,200"\r\nplain\r\n'

    assert rows_from_upload('keywords.CSV', data.encode('utf-8')) == [
        {'query': 'red, blue', 'volume': '1,200'},
        {'query': 'plain', 'volume': ''},
    ]


def test_json_preserves_supported_entries_in_order_and_ignores_other_entries():
    payload = [
        'first',
        None,
        42,
        ['nested'],
        {'QuErY': 'second', 'VOLUME': 0, 'Metadata': {'KeepCase': True}},
        False,
        {},
        'first',
    ]
    data = json.dumps(payload).encode('utf-8-sig')

    assert rows_from_upload('keywords.JSON', data) == [
        {'keyword': 'first'},
        {'query': 'second', 'volume': 0, 'metadata': {'KeepCase': True}},
        {},
        {'keyword': 'first'},
    ]


def test_empty_json_list_returns_no_rows():
    assert rows_from_upload('keywords.json', b'[]') == []


def test_xlsx_reads_first_sheet_and_converts_cells_to_text():
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.append([' Query ', 'VOLUME', 'Notes'])
        sheet.append(['first', 0, None])
        sheet.append(['second', 1200, ' keep spaces '])
        workbook.create_sheet('Other').append(['ignored'])
        with io.BytesIO() as data:
            workbook.save(data)
            result = rows_from_upload('keywords.XLSX', data.getvalue())
    finally:
        workbook.close()

    assert result == [
        {'query': 'first', 'volume': '0', 'notes': ''},
        {'query': 'second', 'volume': '1200', 'notes': ' keep spaces '},
    ]


@pytest.mark.parametrize(
    ('filename', 'data', 'detail'),
    [
        ('keywords.xlsx', b'not a workbook', 'Not a readable .xlsx workbook'),
        ('keywords.csv', b'keyword\n\xff', 'File must be UTF-8 text, CSV, JSON or .xlsx'),
        ('keywords.json', b'["unfinished"', 'Invalid JSON'),
        ('keywords.json', b'{"keyword": "first"}', 'JSON must be a list of strings or objects'),
    ],
    ids=['unreadable-xlsx', 'invalid-utf8', 'invalid-json', 'non-list-json'],
)
def test_invalid_upload_reports_specific_validation_error(filename, data, detail):
    with pytest.raises(HTTPException) as error:
        rows_from_upload(filename, data)

    assert error.value.status_code == 422
    assert error.value.detail == detail
