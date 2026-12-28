import pytest
from fastapi import HTTPException

from app.ingestion.cdr import CanonicalDocument, Element
from app.ingestion.extractors import AssetStatus, ExtractedImage, OcrStatus
from app.services.ingestion_service import (
    MAX_UPLOAD_BYTES,
    _attach_embedded_image_ocr,
    validate_upload,
)


@pytest.mark.parametrize(
    ('filename', 'data', 'status', 'detail'),
    [
        ('', b'', 422, 'File has no extension'),
        ('folder.pdf/report', b'%PDF', 422, 'File has no extension'),
        ('.pdf', b'%PDF', 422, 'File has no extension'),
        ('report.EXE', b'%PDF', 415, "Extension '.exe' is not accepted"),
        ('report.pdf', b'', 422, 'File is empty'),
        ('report.pdf', b'%PD', 422, "File content does not match its '.pdf' extension"),
        ('report.gif', b'GIF90a', 422, "File content does not match its '.gif' extension"),
    ],
)
def test_validate_upload_rejects_invalid_input(filename, data, status, detail):
    with pytest.raises(HTTPException) as exc:
        validate_upload(filename, data)

    assert exc.value.status_code == status
    assert detail in exc.value.detail


@pytest.mark.parametrize(
    ('filename', 'data'),
    [
        ('nested/Report.PDF', b'%PDF'),
        ('image.gif', b'GIF87a'),
        ('image.GIF', b'GIF89a'),
        ('notes.txt', b'x'),
    ],
)
def test_validate_upload_accepts_supported_names_and_content(filename, data):
    assert validate_upload(filename, data) is None


def test_validate_upload_enforces_real_byte_limit():
    oversized = b'x' * (MAX_UPLOAD_BYTES + 1)
    with pytest.raises(HTTPException) as exc:
        validate_upload('notes.txt', oversized)

    assert exc.value.status_code == 413
    assert exc.value.detail == f'File exceeds the {MAX_UPLOAD_BYTES} byte limit.'
    del oversized
    assert validate_upload('notes.txt', b'x' * MAX_UPLOAD_BYTES) is None


def make_image(page, asset_id, status, text=None):
    return ExtractedImage(
        page_number=page,
        asset_id=asset_id,
        byte_size=1024,
        source_hash='a' * 64,
        status=AssetStatus.EXTRACTED,
        ocr_status=status,
        ocr_text=text,
        ocr_engine='test-engine',
        ocr_version='1',
    )


def test_attach_ocr_pairs_by_page_and_image_index_without_reordering_elements():
    later = Element('figure', 1, 0, attributes={'image_index': 2})
    page_scan = Element('figure', 1, 1, attributes={'role': 'page_scan'})
    first = Element('figure', 1, 2, attributes={'caption': 'Original caption'})
    source_image = Element('figure', 1, 3, attributes={'role': 'source_image'})
    paragraph = Element('paragraph', 1, 4, text='Original paragraph')
    other_page = Element('figure', 2, 5)
    elements = [later, page_scan, first, source_image, paragraph, other_page]
    doc = CanonicalDocument('test', '1', elements=list(elements), warnings=['prior warning'])
    images = [
        make_image(1, 'first', OcrStatus.SUCCEEDED, 'Recovered text'),
        make_image(2, 'other-page', OcrStatus.SUCCEEDED, ''),
        make_image(1, 'later', OcrStatus.FAILED, 'Unusable text'),
    ]

    assert _attach_embedded_image_ocr(doc, images) is None

    assert [id(element) for element in doc.elements] == [id(element) for element in elements]
    assert first.attributes == {
        'caption': 'Original caption',
        'asset_id': 'first',
        'ocr_status': 'succeeded',
        'ocr_text': 'Recovered text',
        'ocr_engine': 'test-engine',
        'ocr_version': '1',
    }
    assert later.attributes == {'image_index': 2, 'asset_id': 'later', 'ocr_status': 'failed'}
    assert other_page.attributes == {'asset_id': 'other-page', 'ocr_status': 'succeeded'}
    assert page_scan.attributes == {'role': 'page_scan'}
    assert source_image.attributes == {'role': 'source_image'}
    assert paragraph.attributes == {}
    assert paragraph.text == 'Original paragraph'
    assert doc.warnings == ['prior warning']


def test_attach_ocr_warns_for_mismatched_counts_and_leaves_unpaired_figures_intact():
    matched_with_shortage = Element('figure', 3, 0)
    unmatched = Element('figure', 3, 1, attributes={'image_index': 1, 'caption': 'Keep'})
    matched_with_surplus = Element('figure', 4, 2)
    missing_page = Element('figure', 5, 3)
    doc = CanonicalDocument(
        'test', '1', elements=[matched_with_shortage, unmatched, matched_with_surplus, missing_page]
    )
    images = [
        make_image(3, 'shortage-match', OcrStatus.NOT_ATTEMPTED),
        make_image(4, 'surplus-match', OcrStatus.NOT_ATTEMPTED),
        make_image(4, 'extra', OcrStatus.SUCCEEDED, 'Extra text'),
    ]

    _attach_embedded_image_ocr(doc, images)

    assert matched_with_shortage.attributes == {
        'asset_id': 'shortage-match', 'ocr_status': 'not_attempted'
    }
    assert matched_with_surplus.attributes == {
        'asset_id': 'surplus-match', 'ocr_status': 'not_attempted'
    }
    assert unmatched.attributes == {'image_index': 1, 'caption': 'Keep'}
    assert missing_page.attributes == {}
    assert doc.warnings == [
        'page 3: 2 located figure(s) vs 1 extracted image(s); OCR text attached by order only where both exist',
        'page 4: 1 located figure(s) vs 2 extracted image(s); OCR text attached by order only where both exist',
        'page 5: 1 located figure(s) vs 0 extracted image(s); OCR text attached by order only where both exist',
    ]
