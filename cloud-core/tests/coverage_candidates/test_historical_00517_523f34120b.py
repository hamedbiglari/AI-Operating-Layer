"""Regression tests for local PDF segmentation and link annotations."""

from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers.local_pdf import LocalPdfProvider, _Stats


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


@pytest.mark.parametrize(
    ("left", "right", "expected_text", "expected_rtl_count"),
    [
        pytest.param("جهان", "سلام", "سلام جهان", 1, id="rtl"),
        pytest.param("Hello", "world", "Hello world", 0, id="ltr"),
    ],
)
def test_segments_count_rtl_once_per_segment(left, right, expected_text, expected_rtl_count):
    stats = _Stats()
    provider = LocalPdfProvider()
    words = [
        _word("Notes", 100, 125, 50),
        _word(right, 38, 58, 50),
        _word(left, 10, 34, 50),
    ]

    segments = provider._segments(words, stats)

    assert [segment.text for segment in segments] == [expected_text, "Notes"]
    assert [segment.rtl for segment in segments] == [bool(expected_rtl_count), False]
    assert [(s.x0, s.top, s.x1, s.bottom) for s in segments] == [
        (10, 50, 58, 60),
        (100, 50, 125, 60),
    ]
    assert stats.rtl_digital_segments == expected_rtl_count

    provider._segments([_word("Summary", 10, 48, 80)], stats)

    assert stats.rtl_digital_segments == expected_rtl_count


@pytest.mark.parametrize(
    ("include_uri", "expected_anchor"), [(False, None), (True, "Read more")]
)
def test_read_page_filters_annotations_and_keeps_link_anchor(include_uri, expected_anchor):
    words = [
        _word("Opening", 20, 54, 60),
        _word("paragraph.", 58, 106, 60),
        _word("Read", 20, 42, 100),
        _word("more", 46, 68, 100),
    ]
    href = "https://example.invalid/details"
    annotations = [{"x0": 20, "top": 60, "x1": 106, "bottom": 70}]
    if include_uri:
        annotations.append({"uri": href, "x0": 20, "top": 100, "x1": 68, "bottom": 110})
    pdf_page = SimpleNamespace(
        extract_words=lambda **kwargs: words,
        find_tables=lambda *args: [],
        images=[],
        hyperlinks=annotations,
    )

    elements = LocalPdfProvider()._read_page(
        pdf_page, Page(number=1, width=300, height=400), _Stats(), "eng"
    )

    expected = [("paragraph", "Opening paragraph."), ("paragraph", "Read more")]
    if include_uri:
        expected.append(("link", expected_anchor))
    assert [(element.element_type, element.text) for element in elements] == expected
    if include_uri:
        link = elements[-1]
        assert link.attributes["href"] == href
        assert link.bbox == [20, 100, 68, 110]
        assert link.method == "pdf_annotation"
