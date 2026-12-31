import sys
from types import SimpleNamespace

import pytest

from app.ingestion import extractors
from app.ingestion.extractors import ExtractionLevel, extract_structure


def _install_pypdf(monkeypatch, page_count):
    class _Reader:
        def __init__(self, _path):
            self.pages = list(range(page_count))

    monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(PdfReader=_Reader))


def test_extract_structure_non_pdf_returns_normalize_level(tmp_path):
    path = tmp_path / "notes.docx"
    path.write_text("content", encoding="utf-8")

    result = extract_structure(path)

    assert result.level_used is ExtractionLevel.NORMALIZE
    assert result.notes == [
        "Non-PDF: MarkItDown handles structure for this format"
    ]
    assert result.duration_seconds >= 0


def test_extract_structure_skips_non_extracted_and_missing_payloads_then_uses_ocr(
    tmp_path, monkeypatch
):
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-1.4")
    _install_pypdf(monkeypatch, 2)

    skipped = SimpleNamespace(
        status=object(),
        source_hash="skipped",
        ocr_status=None,
        ocr_text=None,
        ocr_engine=None,
        ocr_version=None,
    )
    missing_payload = SimpleNamespace(
        status=extractors.AssetStatus.EXTRACTED,
        source_hash="missing",
        ocr_status=None,
        ocr_text=None,
        ocr_engine=None,
        ocr_version=None,
    )
    extracted = SimpleNamespace(
        status=extractors.AssetStatus.EXTRACTED,
        source_hash="present",
        ocr_status=None,
        ocr_text=None,
        ocr_engine=None,
        ocr_version=None,
    )

    ocr_calls = []

    monkeypatch.setattr(
        extractors,
        "extract_pdf_tables",
        lambda p: ([{"table": 1}], ["tables found"]),
    )
    monkeypatch.setattr(
        extractors,
        "extract_pdf_images",
        lambda p: (
            [skipped, missing_payload, extracted],
            ["images found"],
            {"present": b"image-bytes"},
        ),
    )

    def fake_ocr(data, *, languages):
        ocr_calls.append((data, languages))
        return extractors.OcrStatus.SUCCEEDED, "recognized text", "5.3"

    monkeypatch.setattr(extractors, "ocr_image", fake_ocr)

    result = extract_structure(path, enable_ocr=True, ocr_languages="deu+eng")

    assert ocr_calls == [(b"image-bytes", "deu+eng")]
    assert result.level_used is ExtractionLevel.OCR
    assert result.tables == [{"table": 1}]
    assert result.images == [skipped, missing_payload, extracted]
    assert result.notes == ["tables found", "images found"]
    assert result.page_count == 2
    assert skipped.ocr_status is None
    assert missing_payload.ocr_status is None
    assert extracted.ocr_status is extractors.OcrStatus.SUCCEEDED
    assert extracted.ocr_text == "recognized text"
    assert extracted.ocr_engine == "tesseract"
    assert extracted.ocr_version == "5.3"


def test_extract_structure_does_not_run_ocr_when_disabled(tmp_path, monkeypatch):
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-1.4")
    _install_pypdf(monkeypatch, 1)

    image = SimpleNamespace(
        status=extractors.AssetStatus.EXTRACTED,
        source_hash="present",
        ocr_status=None,
        ocr_text=None,
        ocr_engine=None,
        ocr_version=None,
    )
    ocr_calls = []

    monkeypatch.setattr(extractors, "extract_pdf_tables", lambda p: ([], []))
    monkeypatch.setattr(
        extractors,
        "extract_pdf_images",
        lambda p: ([image], [], {"present": b"image-bytes"}),
    )
    monkeypatch.setattr(
        extractors,
        "ocr_image",
        lambda *args, **kwargs: ocr_calls.append((args, kwargs)),
    )

    result = extract_structure(path, enable_ocr=False)

    assert ocr_calls == []
    assert result.level_used is ExtractionLevel.STRUCTURE
    assert image.ocr_status is None


def test_extract_structure_keeps_structure_level_when_ocr_finds_no_text(
    tmp_path, monkeypatch
):
    path = tmp_path / "report.pdf"
    path.write_bytes(b"%PDF-1.4")
    _install_pypdf(monkeypatch, 1)

    image = SimpleNamespace(
        status=extractors.AssetStatus.EXTRACTED,
        source_hash="present",
        ocr_status=None,
        ocr_text=None,
        ocr_engine=None,
        ocr_version=None,
    )

    monkeypatch.setattr(extractors, "extract_pdf_tables", lambda p: ([], []))
    monkeypatch.setattr(
        extractors,
        "extract_pdf_images",
        lambda p: ([image], [], {"present": b"image-bytes"}),
    )
    monkeypatch.setattr(
        extractors,
        "ocr_image",
        lambda data, *, languages: (
            extractors.OcrStatus.NO_TEXT_FOUND,
            None,
            "5.3",
        ),
    )

    result = extract_structure(path, enable_ocr=True)

    assert result.level_used is ExtractionLevel.STRUCTURE
    assert image.ocr_status is extractors.OcrStatus.NO_TEXT_FOUND
    assert image.ocr_text is None
    assert image.ocr_engine == "tesseract"
    assert image.ocr_version == "5.3"


def test_extract_structure_notes_pages_beyond_legacy_cap(tmp_path, monkeypatch):
    path = tmp_path / "long.pdf"
    path.write_bytes(b"%PDF-1.4")
    page_count = extractors.MAX_PAGES + 2
    _install_pypdf(monkeypatch, page_count)

    monkeypatch.setattr(extractors, "extract_pdf_tables", lambda p: ([], []))
    monkeypatch.setattr(extractors, "extract_pdf_images", lambda p: ([], [], {}))

    result = extract_structure(path)

    assert result.page_count == page_count
    assert result.level_used is ExtractionLevel.STRUCTURE
    assert result.notes == [
        f"legacy table/image pass covered pages 1–{extractors.MAX_PAGES} of {page_count}; "
        f"pages {extractors.MAX_PAGES + 1}–{page_count} were not scanned for tables or images"
    ]
