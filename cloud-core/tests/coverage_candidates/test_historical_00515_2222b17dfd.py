import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers import local_pdf
from app.ingestion.providers.base import Availability


def test_availability_reports_missing_pdfplumber_without_checking_ocr(monkeypatch):
    monkeypatch.setitem(sys.modules, "pdfplumber", None)
    ocr_probe = Mock()
    monkeypatch.setattr(local_pdf.tess, "tesseract_available", ocr_probe)

    result = local_pdf.LocalPdfProvider().availability()

    assert result == Availability(available=False, reason="pdfplumber is not installed")
    ocr_probe.assert_not_called()


@pytest.mark.parametrize(
    ("ocr_available", "expected_reason"),
    [
        pytest.param(True, None, id="ocr-available"),
        pytest.param(
            False,
            "available; scanned pages cannot be read because tesseract is not installed",
            id="digital-pdfs-only",
        ),
    ],
)
def test_availability_reports_ocr_status_when_pdfplumber_is_present(
    monkeypatch, ocr_available, expected_reason
):
    monkeypatch.setitem(sys.modules, "pdfplumber", ModuleType("pdfplumber"))
    ocr_probe = Mock(return_value=ocr_available)
    monkeypatch.setattr(local_pdf.tess, "tesseract_available", ocr_probe)

    result = local_pdf.LocalPdfProvider().availability()

    assert result == Availability(available=True, reason=expected_reason)
    ocr_probe.assert_called_once_with()


@pytest.mark.parametrize(
    ("include_uri", "expected_anchor"), [(False, None), (True, "Read more")]
)
def test_read_page_filters_annotations_and_keeps_link_anchor(include_uri, expected_anchor):
    words = [
        dict(text=text, x0=x0, x1=x1, top=top, bottom=top + 10,
             size=10, fontname="Helvetica", upright=True)
        for text, x0, x1, top in [
            ("Sample", 40, 70, 80),
            ("body", 74, 94, 80),
            ("text.", 98, 120, 80),
            ("Read", 40, 61, 110),
            ("more", 65, 86, 110),
        ]
    ]
    href = "https://example.invalid/details"
    link_box = dict(x0=39, top=109, x1=87, bottom=121)
    hyperlinks = [link_box]
    if include_uri:
        hyperlinks.append(dict(link_box, uri=href))
    pdf_page = SimpleNamespace(
        extract_words=lambda **_kwargs: words,
        find_tables=lambda *_args: [],
        images=[],
        hyperlinks=hyperlinks,
    )

    elements = local_pdf.LocalPdfProvider()._read_page(
        pdf_page, Page(number=1, width=300, height=400), local_pdf._Stats(), "eng"
    )

    assert [element.text for element in elements if element.element_type == "paragraph"] == [
        "Sample body text.", "Read more"
    ]
    links = [element for element in elements if element.element_type == "link"]
    if expected_anchor is None:
        assert links == []
    else:
        link, = links
        assert link.text == expected_anchor
        assert link.attributes["href"] == href
        assert link.bbox == [39, 109, 87, 121]
