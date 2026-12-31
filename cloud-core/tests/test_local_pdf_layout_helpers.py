"""Behavioral tests for PDF layout, table-span, and confidence helpers."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.ingestion.cdr import CanonicalDocument, Element
from app.ingestion.providers.local_pdf import (
    _Block,
    _Seg,
    _Stats,
    _box,
    _cells,
    _groups,
    _inside,
    _merge_by_position,
    _plausible_unruled_table,
    _xycut,
)


def _element(kind: str, top: float | None, text: str) -> Element:
    bbox = None if top is None else [0.0, top, 10.0, top + 5.0]
    return Element(element_type=kind, text=text, bbox=bbox, page=1, reading_order=0)


def test_unruled_table_gate_rejects_prose_sparse_and_oversized_cells():
    assert _plausible_unruled_table([]) is False
    assert _plausible_unruled_table([["A", None], ["B", ""]]) is False
    assert _plausible_unruled_table([["This is a very long prose sentence"], ["Another long sentence"]]) is False
    assert _plausible_unruled_table([["Name", "Description"], ["Mannitol", "a sugar alcohol"],
                                    ["Glucose", "a simple sugar"]]) is False


@pytest.mark.parametrize("value", ["42", "<4.2", "≈3.5", "~9", "±2", "+1", "-0.1", "1,200.5%"])
def test_unruled_table_accepts_short_dense_numeric_measurements(value):
    assert _plausible_unruled_table([["Treatment", "Percent"], ["Control", value], ["Active", "5%"]]) is True


def test_geometry_helpers_round_coordinates_and_include_margin():
    assert _box(0.126, 1.234, 2.345, 3.456) == [0.13, 1.23, 2.35, 3.46]
    box = [10.0, 20.0, 30.0, 40.0]
    assert _inside({"x0": 8.0, "x1": 12.0, "top": 19.0, "bottom": 21.0}, box)
    assert not _inside({"x0": 0.0, "x1": 2.0, "top": 20.0, "bottom": 22.0}, box)


def test_projection_groups_merge_overlaps_and_split_at_configured_gap():
    a, b, c = object(), object(), object()
    groups = _groups([(5, 9, a), (8, 12, b), (25, 30, c)], 12)
    assert groups == [[a, b], [c]]
    assert _groups([], 12) == []


def _block(x0, x1, top, bottom, *, rtl=False):
    return _Block([_Seg(words=[{"text": "word", "x0": x0, "x1": x1}], x0=x0, top=top, x1=x1,
                        bottom=bottom, size=10, fonts=["Test"], rtl=rtl, upright=True)])


def test_xycut_orders_columns_and_respects_rtl_columns_and_depth_guard():
    left_top, left_bottom = _block(10, 40, 10, 20), _block(10, 40, 30, 40)
    right_top, right_bottom = _block(100, 130, 10, 20), _block(100, 130, 30, 40)
    ltr = _xycut([right_bottom, left_bottom, right_top, left_top], horizontal=False)
    assert ltr == [left_top, left_bottom, right_top, right_bottom]

    rtl = [_block(10, 40, 10, 20, rtl=True), _block(100, 130, 10, 20, rtl=True)]
    assert _xycut(rtl, horizontal=False) == [rtl[1], rtl[0]]

    same_line = [SimpleNamespace(x0=20, x1=30, top=2, bottom=8),
                 SimpleNamespace(x0=0, x1=10, top=2, bottom=8)]
    assert _xycut(same_line, horizontal=True) == [same_line[1], same_line[0]]
    assert _xycut([right_bottom, left_bottom], horizontal=False, depth=13) == [left_bottom, right_bottom]


def test_table_cells_keep_geometry_and_infer_horizontal_and_vertical_spans():
    table = SimpleNamespace(rows=[
        SimpleNamespace(cells=[(0, 0, 10, 5), (10, 0, 20, 5)]),
        SimpleNamespace(cells=[(0, 5, 10, 10), (10, 5, 20, 10)]),
    ])
    cells, spans = _cells(table, [["Merged", None], [None, "Right"]])
    assert spans is True
    assert cells == [
        {"row": 0, "col": 0, "text": "Merged", "rowspan": 2, "colspan": 2,
         "bbox": [0.0, 0.0, 10.0, 5.0]},
        {"row": 1, "col": 1, "text": "Right", "rowspan": 1, "colspan": 1,
         "bbox": [10.0, 5.0, 20.0, 10.0]},
    ]
    plain, no_spans = _cells(SimpleNamespace(), [["A", "B"], [""]])
    assert no_spans is False and len(plain) == 3 and plain[0]["bbox"] is None


def test_merge_by_position_places_figures_and_links_in_page_order():
    top = _element("paragraph", 10, "top")
    bottom = _element("paragraph", 50, "bottom")
    figure = _element("figure", 30, "figure")
    link = _element("link", None, "no geometry")
    assert _merge_by_position([top, bottom, figure, link]) == [link, top, figure, bottom]
    assert _merge_by_position([]) == []


def test_stats_report_document_class_and_dimension_specific_confidence():
    stats = _Stats()
    assert stats.observe_sizes([]) == 10.0
    assert stats.document_class(0) == "unknown"
    assert stats.document_class(1) == "scanned"
    stats.digital_pages = 2
    assert stats.document_class(2) == "digital"
    stats.ocr_pages = 1
    assert stats.document_class(3) == "hybrid"

    block = _Block([
        _Seg(words=[{"text": "text", "x0": 0, "x1": 5}], x0=0, top=0, x1=5, bottom=8,
             size=12, fonts=["Test"], rtl=False, upright=True),
    ])
    assert stats.observe_sizes([block]) == 12
    stats.total_chars = 10
    stats.garbage_chars = 2
    stats.ocr_confidences = [0.7]
    stats.rtl_digital_segments = 1
    stats.table_confidences = [0.8, 0.6]
    stats.figures = 1
    doc = CanonicalDocument(provider="test", provider_version="test")
    doc.elements = [_element("paragraph", 1, "text"), _element("equation_display", 2, "x = 1")]
    doc.elements[0].attributes["rotated"] = True
    confidence = stats.confidence(doc)
    assert confidence.text == 0.613
    assert confidence.layout == 0.55
    assert confidence.table == 0.7 and confidence.equation == 0.35 and confidence.figure == 0.9
