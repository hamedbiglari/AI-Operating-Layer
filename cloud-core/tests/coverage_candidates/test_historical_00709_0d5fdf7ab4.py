from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers.local_pdf import LocalPdfProvider, _Stats


class FakeTable:
    def __init__(self, rows, *, bbox=(1, 2, 30, 40), geometry=None, error=None):
        self._data = rows
        self.bbox = bbox
        self.rows = geometry or []
        self.error = error

    def extract(self):
        if self.error:
            raise self.error
        return self._data


def make_page(ruled=None, text=None, *, ruled_error=None, text_error=None):
    class FakePage:
        def find_tables(self, settings=None):
            if settings is None:
                if ruled_error:
                    raise ruled_error
                return ruled or []
            if text_error:
                raise text_error
            return text or []

    return FakePage()


def test_tables_ruled_detection_drops_blank_rows_and_records_table_metadata():
    table = FakeTable(
        [[" Name ", " Value "], ["", "  "], ["A", " 2 "]],
        geometry=[SimpleNamespace(cells=[]), SimpleNamespace(cells=[]), SimpleNamespace(cells=[])],
    )
    stats = _Stats()

    result = LocalPdfProvider()._tables(make_page([table]), Page(number=3), stats)

    assert len(result) == 1
    element = result[0].element
    assert element.text == "Name\tValue\nA\t2"
    assert element.block_id == "p3-t0"
    assert element.confidence == 0.9
    assert element.method == "pdf_table:lines"
    assert element.attributes["rows"] == [["Name", "Value"], ["A", "2"]]
    assert element.attributes["n_rows"] == 2
    assert element.attributes["n_cols"] == 2
    assert stats.table_confidences == [0.9]


def test_tables_uses_text_strategy_for_plausible_unruled_measurements():
    table = FakeTable([["Treatment", "Percent"], ["Control", "4.2%"], ["Active", "5%"]])
    stats = _Stats()

    result = LocalPdfProvider()._tables(make_page(text=[table]), Page(number=1), stats)

    assert len(result) == 1
    assert result[0].element.method == "pdf_table:text"
    assert result[0].element.confidence == 0.6
    assert result[0].element.attributes["strategy"] == "text"
    assert stats.table_confidences == [0.6]


@pytest.mark.parametrize(
    "rows",
    [
        [["A", "B"]],
        [["A"], ["B"]],
        [["This is a very long prose sentence"], ["Another long sentence"]],
    ],
)
def test_tables_rejects_non_table_candidates(rows):
    ruled = FakeTable(rows)
    text = FakeTable(rows)
    stats = _Stats()

    result = LocalPdfProvider()._tables(make_page([ruled], [text]), Page(number=1), stats)

    assert result == []
    assert stats.table_confidences == []


def test_tables_recovers_from_ruled_search_and_extract_failures():
    bad = FakeTable([["x", "y"], ["z", "1"]], error=ValueError("cannot extract"))
    valid = FakeTable([["Treatment", "Percent"], ["Control", "4%"], ["Active", "5%"]])
    stats = _Stats()

    result = LocalPdfProvider()._tables(
        make_page([bad], [valid], ruled_error=RuntimeError("ruled search failed")),
        Page(number=2),
        stats,
    )

    assert len(result) == 1
    assert result[0].element.method == "pdf_table:text"
    assert result[0].element.text == "Treatment\tPercent\nControl\t4%\nActive\t5%"
    assert stats.table_confidences == [0.6]


def test_tables_returns_empty_when_both_search_strategies_fail():
    stats = _Stats()
    result = LocalPdfProvider()._tables(
        make_page(ruled_error=RuntimeError("lines"), text_error=RuntimeError("text")),
        Page(number=1),
        stats,
    )
    assert result == []
    assert stats.table_confidences == []


def test_tables_skips_candidate_with_no_nonblank_rows():
    table = FakeTable([[None, "  "], ["", None]])
    stats = _Stats()

    result = LocalPdfProvider()._tables(make_page([table]), Page(number=4), stats)

    assert result == []
    assert stats.table_confidences == []


def test_tables_preserves_none_cells_in_rows_and_emits_text_as_empty_cell():
    table = FakeTable([[None, " Measurement "], ["Control", " 4.2% "]])
    stats = _Stats()

    result = LocalPdfProvider()._tables(make_page([table]), Page(number=5), stats)

    assert len(result) == 1
    element = result[0].element
    assert element.text == "\tMeasurement\nControl\t4.2%"
    assert element.attributes["rows"] == [[None, "Measurement"], ["Control", "4.2%"]]
    assert element.attributes["n_rows"] == 2
    assert element.attributes["n_cols"] == 2
    assert stats.table_confidences == [0.9]


def test_tables_infers_merged_cell_span_and_adjusts_confidence():
    table = FakeTable(
        [["Merged", None], ["Other", "Right"]],
        geometry=[
            SimpleNamespace(cells=[(1, 2, 10, 8), (10, 2, 20, 8)]),
            SimpleNamespace(cells=[(1, 8, 10, 14), (10, 8, 20, 14)]),
        ],
    )
    stats = _Stats()

    result = LocalPdfProvider()._tables(make_page([table]), Page(number=6), stats)

    assert len(result) == 1
    element = result[0].element
    assert element.attributes["spans_inferred"] is True
    assert element.confidence == 0.81
    assert element.attributes["cells"] == [
        {"row": 0, "col": 0, "text": "Merged", "rowspan": 1, "colspan": 2,
         "bbox": [1.0, 2.0, 10.0, 8.0]},
        {"row": 1, "col": 0, "text": "Other", "rowspan": 1, "colspan": 1,
         "bbox": [1.0, 8.0, 10.0, 14.0]},
        {"row": 1, "col": 1, "text": "Right", "rowspan": 1, "colspan": 1,
         "bbox": [10.0, 8.0, 20.0, 14.0]},
    ]
    assert stats.table_confidences == [0.81]
