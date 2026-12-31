import csv
import io
from collections.abc import Callable

import openpyxl
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.models.enums import QueryPriority
from app.schemas.query import QueryImportRow
from app.services.query_service import _build_import_row, parse_csv_rows, parse_excel_rows


def _csv_bytes(rows) -> bytes:
    with io.StringIO(newline="") as buffer:
        csv.writer(buffer).writerows(rows)
        return buffer.getvalue().encode("utf-8-sig")


def _xlsx_bytes(rows, *, second_sheet_rows=()) -> bytes:
    workbook = openpyxl.Workbook()
    try:
        for row in rows:
            workbook.worksheets[0].append(row)
        if second_sheet_rows:
            second_sheet = workbook.create_sheet()
            for row in second_sheet_rows:
                second_sheet.append(row)
        with io.BytesIO() as buffer:
            workbook.save(buffer)
            return buffer.getvalue()
    finally:
        workbook.close()


@pytest.fixture(params=["csv", "xlsx"])
def parse_rows(request) -> Callable:
    if request.param == "csv":
        return lambda rows: parse_csv_rows(_csv_bytes(rows))
    return lambda rows: parse_excel_rows(_xlsx_bytes(rows))


def test_parsers_preserve_order_and_convert_populated_fields(parse_rows):
    rows = parse_rows([
        (" Query ", "SEARCH_VOLUME", "Priority", "Language", "country", "commercial_value", "unused"),
        (" قیمت ترنجبین ", 1200, " HIGH ", " fa ", " IR ", 2.5, "ignored"),
        ("   ", "invalid volume", "invalid priority"),
        ('taranjabin, "benefits"', 300, "medium"),
        ("قیمت ترنجبین", 0, None, None, None, 0),
    ])

    assert rows == [
        QueryImportRow(
            query="قیمت ترنجبین", search_volume=1200, priority=QueryPriority.HIGH,
            language="fa", country="IR", commercial_value=2.5,
        ),
        QueryImportRow(query='taranjabin, "benefits"', search_volume=300),
        QueryImportRow(query="قیمت ترنجبین", search_volume=0, commercial_value=0.0),
    ]


def test_parsers_reject_query_above_schema_length_limit(parse_rows):
    longest_query = "x" * 1000
    assert parse_rows([("query",), (longest_query,)]) == [QueryImportRow(query=longest_query)]

    with pytest.raises(ValidationError) as error:
        parse_rows([("query",), (longest_query + "x",)])

    assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
        (("query",), "string_too_long"),
    ]


@pytest.mark.parametrize(
    ("payload", "detail"),
    [
        (b"query\n\xff\n", "CSV file must be UTF-8 encoded."),
        (b"", "CSV must have a 'query' column header."),
        (b"keyword,volume\nexample,1200\n", "CSV must have a 'query' column header."),
        (b"query\n", "CSV contained no usable query rows."),
        (b"query,search_volume\n,invalid\n   ,123\n", "CSV contained no usable query rows."),
    ],
    ids=["invalid-utf8", "empty-file", "missing-query-header", "header-only", "blank-queries"],
)
def test_parse_csv_rows_reports_invalid_uploads(payload, detail):
    with pytest.raises(HTTPException) as error:
        parse_csv_rows(payload)

    assert error.value.status_code == 422
    assert error.value.detail == detail


def test_parse_excel_rows_uses_first_sheet_and_handles_empty_cells():
    payload = _xlsx_bytes(
        [
            (None, " Query ", " Language ", "search_volume"),
            ("ignored", None, "fa", "invalid volume"),
            (None, "   ", "fa", "invalid volume"),
            (None, 42, None, 3.75),
            (None, " text ", "   "),
            (None, "=1+1", "fa", 5),
        ],
        second_sheet_rows=[("query",), ("other sheet",)],
    )

    assert parse_excel_rows(payload) == [
        QueryImportRow(query="42", search_volume=3),
        QueryImportRow(query="text"),
    ]


@pytest.mark.parametrize(
    ("first_sheet_rows", "detail"),
    [
        ([], "Excel file is empty."),
        (
            [("keyword", "volume"), ("example", 1200)],
            "Excel file must have a 'query' column header (in its first sheet's first row).",
        ),
        ([("query",)], "Excel file contained no usable query rows."),
        (
            [("query", "search_volume"), (None, "invalid"), ("   ", 123)],
            "Excel file contained no usable query rows.",
        ),
    ],
    ids=["empty-sheet", "missing-query-header", "header-only", "blank-queries"],
)
def test_parse_excel_rows_reports_invalid_first_sheet(first_sheet_rows, detail):
    payload = _xlsx_bytes(first_sheet_rows, second_sheet_rows=[("query",), ("usable",)])

    with pytest.raises(HTTPException) as error:
        parse_excel_rows(payload)

    assert error.value.status_code == 422
    assert error.value.detail == detail


def test_parse_excel_rows_rejects_corrupt_workbook():
    with pytest.raises(HTTPException) as error:
        parse_excel_rows(b"this is not a real xlsx file")

    assert error.value.status_code == 422
    assert error.value.detail == "File is not a valid .xlsx workbook."


@pytest.mark.parametrize("fields", [{}, {"query": None}, {"query": ""}])
def test_build_import_row_ignores_unusable_query_before_reading_other_fields(fields):
    requested_keys = []

    def get(key):
        requested_keys.append(key)
        return fields.get(key)

    assert _build_import_row(get) is None
    assert requested_keys == ["query"]


def test_build_import_row_defaults_optional_fields():
    fields = {"query": "example", "language": "", "priority": ""}

    assert _build_import_row(fields.get) == QueryImportRow(
        query="example", language="en", country=None, search_volume=None,
        commercial_value=None, priority=QueryPriority.MEDIUM,
    )


def test_build_import_row_rejects_invalid_optional_numeric_value():
    fields = {"query": "example", "search_volume": "many"}

    with pytest.raises(ValueError, match="many"):
        _build_import_row(fields.get)
