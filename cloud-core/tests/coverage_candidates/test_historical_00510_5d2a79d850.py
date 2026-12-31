import pytest
from PIL import Image

from app.ingestion.cdr import CanonicalDocument, Page
from app.ingestion.orchestrator import Candidate, ExtractionOutcome, _image_inventory


def test_processing_state_is_failed_without_a_selection_even_when_flagged():
    outcome = ExtractionOutcome()
    assert outcome.processing_state == "failed"

    outcome.candidates.append(
        Candidate(provider="local", provider_version="1", status="failed", reason="extraction failed")
    )
    outcome.review_reasons.append("no_successful_provider")
    assert outcome.selected is None
    assert outcome.processing_state == "failed"


def test_processing_state_tracks_incomplete_pages_and_review_flags():
    page = Page(number=1, processed=True)
    document = CanonicalDocument(provider="local", provider_version="1", pages=[page]).finalize()
    selected = Candidate(provider="local", provider_version="1", status="succeeded", document=document)
    outcome = ExtractionOutcome(candidates=[selected], selected=selected)
    assert outcome.processing_state == "processed"

    outcome.review_reasons.append("low_extraction_confidence")
    assert outcome.processing_state == "needs_review"

    page.processed = False
    document.unprocessed_pages.append(1)
    assert outcome.processing_state == "partially_processed"

    outcome.review_reasons.clear()
    assert outcome.processing_state == "partially_processed"

    page.processed = True
    document.unprocessed_pages.clear()
    assert outcome.processing_state == "processed"


@pytest.mark.parametrize("size", [(1, 1), (23, 11)], ids=["one-pixel", "non-square"])
def test_image_inventory_records_geometry_and_marks_ocr_pending(tmp_path, size):
    path = tmp_path / "scan.png"
    with Image.new("RGB", size) as source:
        source.save(path)

    document = _image_inventory(path)

    assert isinstance(document, CanonicalDocument)
    assert (document.provider, document.provider_version, document.document_class) == ("inventory", "1", "scanned")
    assert document.page_count == 1
    page, = document.pages
    assert page.number == 1
    assert (page.width, page.height) == size
    assert page.text_source == "none"
    assert page.processed is False
    assert document.unprocessed_pages == [1]
    assert document.partially_processed is True
    assert "ocr_unavailable_for_image" in document.review_reasons

    figure, = document.elements
    assert (figure.element_type, figure.page, figure.reading_order) == ("figure", 1, 0)
    assert figure.bbox == [0, 0, *size]
    assert figure.block_id == "p1-image"
    assert figure.method == "whole_image"
    assert figure.confidence == 1.0
    assert figure.attributes["role"] == "source_image"
    assert figure.attributes["interpreted"] is False
    assert figure.text is None


@pytest.mark.parametrize("payload", [None, b"this is not an image"], ids=["missing-file", "invalid-image"])
def test_image_inventory_returns_none_when_pillow_cannot_open_input(tmp_path, payload):
    path = tmp_path / "scan.png"
    if payload is not None:
        path.write_bytes(payload)

    assert _image_inventory(path) is None
