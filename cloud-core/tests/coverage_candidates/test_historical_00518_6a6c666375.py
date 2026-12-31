"""Regression tests for local PDF reading order and hyperlink annotations."""

from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers.local_pdf import LocalPdfProvider, _Block, _Seg, _Stats


def test_reading_order_on_empty_page():
    assert LocalPdfProvider._reading_order([], page_width=600, page_height=800) == []


def _block(text, x0, x1, top, bottom, *, rtl=False):
    return _Block([
        _Seg(
            words=[{"text": text, "x0": x0, "x1": x1}],
            x0=x0,
            x1=x1,
            top=top,
            bottom=bottom,
            size=10,
            fonts=["Helvetica"],
            rtl=rtl,
            upright=True,
        )
    ])


@pytest.mark.parametrize("rtl", [False, True], ids=["ltr", "rtl"])
def test_reading_order_keeps_margins_outside_body_columns(rtl):
    header_left = _block("Header left", 20, 100, 8, 18)
    header_right = _block("Header right", 480, 560, 8, 18)
    left_first = _block("Left first", 20, 240, 150, 160, rtl=rtl)
    left_second = _block("Left second", 20, 240, 170, 180, rtl=rtl)
    right_first = _block("Right first", 340, 560, 150, 160, rtl=rtl)
    right_second = _block("Right second", 340, 560, 170, 180, rtl=rtl)
    footer = _block("Footer", 270, 320, 770, 780)
    items = [
        footer, right_second, header_right, left_second, right_first, header_left, left_first
    ]

    left_column = [left_first, left_second]
    right_column = [right_first, right_second]
    body = right_column + left_column if rtl else left_column + right_column

    assert LocalPdfProvider._reading_order(items, page_width=600, page_height=800) == [
        header_left, header_right, *body, footer
    ]


def _word(text, x0, x1, top):
    return {
        "text": text,
        "x0": x0,
        "x1": x1,
        "top": top,
        "bottom": top + 10,
        "size": 10,
        "fontname": "Helvetica",
        "upright": True,
    }


@pytest.mark.parametrize("has_uri, anchor", [(False, None), (True, "Read more")])
def test_read_page_filters_annotations_and_keeps_link_anchor(has_uri, anchor):
    words = [
        _word("Introductory", 40, 100, 120),
        _word("text.", 103, 125, 120),
        _word("Read", 40, 63, 180),
        _word("more", 66, 89, 180),
    ]
    link_box = {"x0": 38, "x1": 91, "top": 178, "bottom": 192}
    uri = "https://example.invalid/details"
    annotations = [{"x0": 38, "x1": 127, "top": 118, "bottom": 132}]
    if has_uri:
        annotations.append({**link_box, "uri": uri})
    pdf_page = SimpleNamespace(
        extract_words=lambda **kwargs: words,
        find_tables=lambda *args: [],
        images=[],
        hyperlinks=annotations,
    )
    page = Page(number=1, width=600, height=800)

    elements = LocalPdfProvider()._read_page(pdf_page, page, _Stats(), "eng")

    expected = [("paragraph", "Introductory text."), ("paragraph", "Read more")]
    if has_uri:
        expected.insert(1, ("link", anchor))
    assert [(element.element_type, element.text) for element in elements] == expected
    if has_uri:
        link = elements[1]
        assert link.attributes["href"] == uri
        assert link.bbox == [38.0, 178.0, 91.0, 192.0]
