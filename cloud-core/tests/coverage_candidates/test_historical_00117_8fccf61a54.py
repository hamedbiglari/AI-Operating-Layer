from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Element
from app.ingestion.providers.base import ProviderFailed
from app.ingestion.providers.local_pdf import LocalPdfProvider
from tests.pdf_writer import PdfPage, build_pdf


class _Pdf:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _page():
    return SimpleNamespace(width=612, height=792, rotation=0)


def _element(text="kept page"):
    return Element(element_type="paragraph", text=text, page=1, reading_order=99)


def test_extract_retains_other_pages_and_reports_page_extraction_failure(monkeypatch, tmp_path):
    pages = [_page(), _page()]
    monkeypatch.setattr("pdfplumber.open", lambda _path: _Pdf(pages))
    provider = LocalPdfProvider()
    kept = _element()

    def read_page(page, canonical_page, stats, languages):
        if page is pages[0]:
            raise ValueError("bad page")
        canonical_page.text_source = "digital"
        stats.digital_pages += 1
        return [kept]

    monkeypatch.setattr(provider, "_read_page", read_page)
    doc = provider.extract(tmp_path / "input.pdf")

    assert doc.page_count == 2
    assert doc.unprocessed_pages == [1]
    assert "page_extraction_failed" in doc.review_reasons
    assert doc.pages[0].processed is False
    assert doc.pages[0].text_source == "none"
    assert doc.pages[0].note == "page failed: ValueError: bad page"
    assert doc.pages[1].processed is True
    assert doc.elements == [kept]
    assert kept.reading_order == 0


def test_extract_marks_rtl_text_order_for_manual_review(monkeypatch, tmp_path):
    monkeypatch.setattr("pdfplumber.open", lambda _path: _Pdf([_page()]))
    provider = LocalPdfProvider()
    element = _element("متن فارسی")

    def read_rtl(_page, canonical_page, stats, _languages):
        canonical_page.text_source = "digital"
        stats.digital_pages += 1
        stats.rtl_digital_segments = 1
        return [element]

    monkeypatch.setattr(provider, "_read_page", read_rtl)
    doc = provider.extract(tmp_path / "rtl.pdf")

    assert "rtl_digital_text_order_unverified" in doc.review_reasons
    assert doc.elements[0].direction == "rtl"


def test_extract_warns_when_rotated_text_is_significant(monkeypatch, tmp_path):
    monkeypatch.setattr("pdfplumber.open", lambda _path: _Pdf([_page()]))
    provider = LocalPdfProvider()

    def read_rotated(_page, canonical_page, stats, _languages):
        canonical_page.text_source = "digital"
        stats.digital_pages += 1
        stats.total_chars = 10
        stats.rotated_chars = 1
        return []

    monkeypatch.setattr(provider, "_read_page", read_rotated)
    doc = provider.extract(tmp_path / "rotated.pdf")

    assert any("rotated or vertical text" in warning for warning in doc.warnings)


@pytest.mark.parametrize("data", [b"", b"not a PDF"])
def test_extract_wraps_pdf_open_errors_as_provider_failed(tmp_path, data):
    path = tmp_path / "invalid.pdf"
    path.write_bytes(data)

    with pytest.raises(ProviderFailed, match=r"^cannot open PDF:"):
        LocalPdfProvider().extract(path)


def test_extract_reads_a_small_generated_pdf(tmp_path):
    path = tmp_path / "simple.pdf"
    path.write_bytes(build_pdf([PdfPage().text(40, 40, "A small local PDF fixture")]))

    doc = LocalPdfProvider().extract(path)

    assert doc.page_count == 1
    assert doc.pages[0].processed is True
    assert doc.pages[0].text_source == "digital"
    assert any("small local PDF fixture" in (element.text or "") for element in doc.elements)
