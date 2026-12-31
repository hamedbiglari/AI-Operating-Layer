from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ingestion.cdr import Page
from app.ingestion.providers import local_pdf
from app.ingestion.providers.local_pdf import _Stats


class _RenderedImage:
    def __init__(self):
        self.saved_to = None

    def save(self, path):
        self.saved_to = Path(path)
        self.saved_to.write_bytes(b"test image")


class _Page:
    def __init__(self, *, error=None):
        self.rendered = _RenderedImage()
        self.resolution = None
        self.error = error

    def to_image(self, *, resolution):
        self.resolution = resolution
        if self.error:
            raise self.error
        return SimpleNamespace(original=self.rendered)


def _image():
    return {"x0": 1.234, "top": 2.345, "x1": 30.126, "bottom": 40.456}


def test_ocr_unavailable_preserves_scan_figure_and_marks_page_unread(monkeypatch):
    monkeypatch.setattr(local_pdf.tess, "tesseract_available", lambda: False)
    page, model, stats = _Page(), Page(number=3), _Stats()

    elements = local_pdf.LocalPdfProvider()._ocr_page(page, model, stats, "eng", [_image()])

    assert len(elements) == 1
    figure = elements[0]
    assert (figure.element_type, figure.page, figure.bbox) == ("figure", 3, [1.23, 2.35, 30.13, 40.46])
    assert figure.block_id == "p3-scan0"
    assert figure.method == "pdf_image_object"
    assert figure.attributes == {"image_index": 0, "role": "page_scan", "interpreted": False}
    assert (model.text_source, model.processed) == ("none", False)
    assert "tesseract is not installed" in model.note
    assert stats.scanned_pages_unread == 1
    assert stats.ocr_pages == 0


@pytest.mark.parametrize("error", [OSError("render failed"), RuntimeError("write failed")])
def test_ocr_failure_marks_page_unread_and_returns_scan_figure(monkeypatch, error):
    monkeypatch.setattr(local_pdf.tess, "tesseract_available", lambda: True)
    page = _Page(error=error)
    model, stats = Page(number=2), _Stats()

    elements = local_pdf.LocalPdfProvider()._ocr_page(page, model, stats, "eng", [_image()])

    assert len(elements) == 1 and elements[0].block_id == "p2-scan0"
    assert model.text_source == "none" and model.processed is False
    assert model.note == f"OCR failed: {type(error).__name__}"
    assert stats.scanned_pages_unread == 1 and stats.ocr_pages == 0


def test_ocr_success_scales_paragraph_and_line_geometry_and_records_confidence(monkeypatch):
    monkeypatch.setattr(local_pdf.tess, "tesseract_available", lambda: True)
    monkeypatch.setattr(local_pdf, "OCR_RESOLUTION", 144)
    line = SimpleNamespace(text="recognized words", bbox=[1, 2, 9, 12], confidence=0.75)
    paragraph = SimpleNamespace(text="recognized words", bbox=[1, 2, 9, 12], confidence=0.75, lines=[line])
    observed = {}

    def ocr(path, languages):
        observed["path"] = Path(path)
        observed["exists_during_call"] = Path(path).is_file()
        observed["languages"] = languages
        return [paragraph]

    monkeypatch.setattr(local_pdf.tess, "ocr_image_file", ocr)
    monkeypatch.setattr(local_pdf.tess, "tesseract_version", lambda: "5.test")
    page, model, stats = _Page(), Page(number=4), _Stats()

    elements = local_pdf.LocalPdfProvider()._ocr_page(page, model, stats, "eng+fas", [_image()])

    assert page.resolution == 144
    assert observed["exists_during_call"] is True
    assert observed["languages"] == "eng+fas"
    assert not observed["path"].exists()
    assert model.text_source == "ocr"
    assert stats.ocr_pages == 1 and stats.scanned_pages_unread == 0
    assert stats.ocr_confidences == [0.75]
    assert [element.element_type for element in elements] == ["figure", "paragraph"]
    text = elements[1]
    assert text.text == "recognized words"
    assert text.bbox == [0.5, 1.0, 4.5, 6.0]
    assert text.lines == [{"text": "recognized words", "bbox": [0.5, 1.0, 4.5, 6.0], "confidence": 0.75}]
    assert text.block_id == "p4-ocr0" and text.confidence == 0.75
    assert text.method == "ocr"
    assert text.attributes == {"ocr_engine": "tesseract", "ocr_version": "5.test", "ocr_languages": "eng+fas"}


def test_ocr_success_maps_missing_confidence_to_zero_for_document_stats(monkeypatch):
    monkeypatch.setattr(local_pdf.tess, "tesseract_available", lambda: True)
    paragraph = SimpleNamespace(text="unscored", bbox=[0, 0, 10, 10], confidence=None, lines=[])
    monkeypatch.setattr(local_pdf.tess, "ocr_image_file", lambda path, languages: [paragraph])
    monkeypatch.setattr(local_pdf.tess, "tesseract_version", lambda: None)
    model, stats = Page(number=1), _Stats()

    elements = local_pdf.LocalPdfProvider()._ocr_page(_Page(), model, stats, "eng", [])

    assert model.text_source == "ocr" and stats.ocr_pages == 1
    assert stats.ocr_confidences == [0.0]
    assert len(elements) == 1 and elements[0].confidence is None
    assert elements[0].attributes["ocr_version"] is None
