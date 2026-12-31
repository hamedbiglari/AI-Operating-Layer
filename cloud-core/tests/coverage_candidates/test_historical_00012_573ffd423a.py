"""Regression tests for observable image OCR extraction behavior."""
from pathlib import Path

import pytest
from PIL import Image

from app.ingestion.providers import ocr as tess
from app.ingestion.providers.base import ProviderFailed, ProviderUnavailable
from app.ingestion.providers.image_provider import ImageOcrProvider


@pytest.fixture
def synthetic_image(tmp_path):
    path = tmp_path / "synthetic.png"
    Image.new("RGB", (80, 40), color="white").save(path)
    return path


def test_extract_rejects_unavailable_tesseract_before_reading_image(synthetic_image, monkeypatch):
    monkeypatch.setattr(tess, "tesseract_available", lambda: False)
    monkeypatch.setattr(
        Image, "open", lambda *_: pytest.fail("image should not be opened when OCR is unavailable")
    )
    provider = ImageOcrProvider()

    availability = provider.availability()
    assert availability.available is False
    assert availability.reason == "tesseract is not installed"
    with pytest.raises(ProviderUnavailable, match="tesseract is not installed"):
        provider.extract(synthetic_image)


def test_extract_wraps_unreadable_image(synthetic_image, monkeypatch):
    monkeypatch.setattr(tess, "tesseract_available", lambda: True)

    def fail_open(_path):
        raise OSError("bad image")

    monkeypatch.setattr(Image, "open", fail_open)
    with pytest.raises(ProviderFailed, match="unreadable image: OSError") as exc:
        ImageOcrProvider().extract(synthetic_image)
    assert isinstance(exc.value.__cause__, OSError)


def test_extract_wraps_ocr_error_and_marks_retryable(synthetic_image, monkeypatch):
    monkeypatch.setattr(tess, "tesseract_available", lambda: True)

    def fail_ocr(_path, _languages):
        raise RuntimeError("engine failed")

    monkeypatch.setattr(tess, "ocr_image_file", fail_ocr)
    with pytest.raises(ProviderFailed, match="OCR failed: RuntimeError: engine failed") as exc:
        ImageOcrProvider().extract(synthetic_image)
    assert exc.value.retryable is True
    assert isinstance(exc.value.__cause__, RuntimeError)


def test_extract_uses_option_language_and_paragraph_union_geometry(synthetic_image, monkeypatch):
    monkeypatch.setattr(tess, "tesseract_available", lambda: True)
    calls = []

    def fake_ocr(path, languages):
        calls.append((path, languages))
        return [
            tess.OcrParagraph(lines=[
                tess.OcrLine(text="Local OCR", bbox=[3, 5, 33, 15], confidence=0.8),
                tess.OcrLine(text="second line", bbox=[4, 17, 38, 27], confidence=0.6),
            ])
        ]

    monkeypatch.setattr(tess, "ocr_image_file", fake_ocr)
    doc = ImageOcrProvider(ocr_languages="eng").extract(
        synthetic_image, options={"ocr_languages": "eng+fra"}
    )

    assert calls == [(synthetic_image, "eng+fra")]
    assert doc.provider == "image_ocr"
    assert doc.document_class == "scanned"
    assert doc.config == {"ocr_languages": "eng+fra"}
    assert doc.pages[0].number == 1
    assert (doc.pages[0].width, doc.pages[0].height) == (80, 40)
    assert doc.pages[0].text_source == "ocr"
    assert doc.pages[0].note == "coordinates are image pixels"
    figure, paragraph = doc.elements
    assert (figure.element_type, figure.reading_order, figure.bbox) == (
        "figure", 0, [0, 0, 80, 40]
    )
    assert figure.block_id == "p1-image"
    assert figure.attributes == {"role": "source_image", "interpreted": False}
    assert (paragraph.element_type, paragraph.text, paragraph.reading_order) == (
        "paragraph", "Local OCR\nsecond line", 1
    )
    assert paragraph.bbox == [3, 5, 38, 27]
    assert paragraph.block_id == "p1-ocr1"
    assert paragraph.method == "ocr"
    assert paragraph.lines == [
        {"text": "Local OCR", "bbox": [3, 5, 33, 15], "confidence": 0.8},
        {"text": "second line", "bbox": [4, 17, 38, 27], "confidence": 0.6},
    ]
    assert paragraph.attributes == {
        "ocr_engine": "tesseract", "ocr_languages": "eng+fra"
    }
    assert doc.confidence.text == 0.7
    assert doc.confidence.figure == 1.0
    assert "ocr_found_no_text" not in doc.review_reasons


def test_extract_falls_back_to_provider_language_for_empty_option(synthetic_image, monkeypatch):
    monkeypatch.setattr(tess, "tesseract_available", lambda: True)
    calls = []
    monkeypatch.setattr(
        tess, "ocr_image_file", lambda path, languages: calls.append((path, languages)) or []
    )

    doc = ImageOcrProvider(ocr_languages="deu").extract(
        synthetic_image, options={"ocr_languages": ""}
    )

    assert calls == [(synthetic_image, "deu")]
    assert doc.config["ocr_languages"] == "deu"
    assert doc.review_reasons == ["ocr_found_no_text"]
    assert doc.confidence.text is None
    assert doc.confidence.figure == 1.0
    assert [element.element_type for element in doc.elements] == ["figure"]


def test_extract_keeps_paragraph_order_and_averages_available_confidence(synthetic_image, monkeypatch):
    monkeypatch.setattr(tess, "tesseract_available", lambda: True)
    paragraphs = [
        tess.OcrParagraph(lines=[tess.OcrLine(text="first", bbox=[1, 2, 8, 9], confidence=0.4)]),
        tess.OcrParagraph(lines=[tess.OcrLine(text="second", bbox=[9, 2, 20, 9], confidence=None)]),
        tess.OcrParagraph(lines=[tess.OcrLine(text="third", bbox=[1, 10, 12, 18], confidence=0.8)]),
    ]
    monkeypatch.setattr(tess, "ocr_image_file", lambda *_: paragraphs)

    doc = ImageOcrProvider().extract(synthetic_image)

    assert [(item.text, item.reading_order, item.block_id) for item in doc.elements] == [
        (None, 0, "p1-image"),
        ("first", 1, "p1-ocr1"),
        ("second", 2, "p1-ocr2"),
        ("third", 3, "p1-ocr3"),
    ]
    assert doc.confidence.text == 0.4
    assert doc.review_reasons == []
