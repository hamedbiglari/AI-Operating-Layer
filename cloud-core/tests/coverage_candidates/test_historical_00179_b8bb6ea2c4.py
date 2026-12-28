from pathlib import Path
from unittest.mock import Mock

import pytest

from app.ingestion import pipeline
from app.ingestion.converter import ConversionResult, ConversionStatus, DocumentConverter
from app.ingestion.extractors import (
    AssetStatus,
    ExtractedImage,
    ExtractedTable,
    ExtractionLevel,
    ExtractionResult,
    OcrStatus,
)


DOCUMENT = Path('input.pdf')
PDF_MIME = 'application/pdf'


def make_conversion(status, markdown=None, error=None):
    return ConversionResult(
        status=status,
        markdown=markdown,
        converter_name='fixture-converter',
        converter_version='1',
        source_hash='a' * 64,
        source_size_bytes=4096,
        source_mime_type=PDF_MIME,
        output_size_bytes=len((markdown or '').encode('utf-8')),
        duration_seconds=0.0,
        error=error,
    )


def make_image(asset_id, page, ocr_status, text=None, *, status=AssetStatus.EXTRACTED):
    return ExtractedImage(
        page_number=page,
        asset_id=asset_id,
        byte_size=2048,
        source_hash='a' * 64,
        status=status,
        ocr_status=ocr_status,
        ocr_text=text,
        ocr_engine='fixture-ocr' if ocr_status == OcrStatus.SUCCEEDED else None,
    )


def make_table(page, rows):
    markdown = '\n'.join(['| ماده | مقدار |', '| --- | --- |', *(
        f'| {name} | {amount} |' for name, amount in rows
    )])
    return ExtractedTable(
        page_number=page,
        row_count=len(rows),
        column_count=2,
        headers=['ماده', 'مقدار'],
        rows=rows,
        markdown=markdown,
        strategy='lines',
        confidence=0.9,
    )


@pytest.fixture
def boundaries(monkeypatch):
    converter = Mock(spec=DocumentConverter)
    extract = Mock(spec=pipeline.extract_structure)
    monkeypatch.setattr(pipeline, 'extract_structure', extract)
    return converter, extract


def test_assemble_orders_body_table_ocr_and_uninterpreted_images():
    conversion = make_conversion(ConversionStatus.SUCCEEDED, '  # ترنجبین\n')
    extraction = ExtractionResult(
        level_used=ExtractionLevel.OCR,
        tables=[make_table(1, []), make_table(2, [['ترنجبین', '۴۲']])],
        images=[
            make_image('figure', 5, OcrStatus.NOT_ATTEMPTED),
            make_image('scan-a', 3, OcrStatus.SUCCEEDED, 'Recovered caption'),
            make_image('scan-b', 4, OcrStatus.SUCCEEDED, 'Second caption'),
        ],
    )

    markdown, block_count = pipeline._assemble(conversion, extraction)

    assert block_count == 2
    assert markdown.startswith('# ترنجبین\n')
    assert markdown.index('## Extracted tables') < markdown.index('## Text recovered from images')
    assert '### Table 1 (page 2, strategy=lines, confidence=0.9)' in markdown
    assert '### Table 2' not in markdown
    assert '| ترنجبین | ۴۲ |' in markdown
    first_block = (
        '*[Image OCR — page 3, asset scan-a, engine fixture-ocr]*\n\n'
        'Recovered caption\n\n*[End OCR]*'
    )
    second_block = (
        '*[Image OCR — page 4, asset scan-b, engine fixture-ocr]*\n\n'
        'Second caption\n\n*[End OCR]*'
    )
    assert markdown.index(first_block) < markdown.index(second_block)
    assert markdown.index(second_block) < markdown.index('## Images present but not interpreted')
    assert markdown.endswith(
        '- page 5, asset `figure` (2048 bytes) — status `extracted`, '
        'OCR `not_attempted`. Not interpreted; no claim is made about its content.\n'
    )


@pytest.mark.parametrize(
    'ocr_status',
    [OcrStatus.NOT_ATTEMPTED, OcrStatus.NO_TEXT_FOUND, OcrStatus.UNAVAILABLE, OcrStatus.FAILED],
)
def test_assemble_records_unreadable_images_without_ocr_blocks(ocr_status):
    conversion = make_conversion(ConversionStatus.SUCCEEDED, 'Body')
    extraction = ExtractionResult(
        level_used=ExtractionLevel.STRUCTURE,
        images=[make_image('figure', 2, ocr_status)],
    )

    markdown, block_count = pipeline._assemble(conversion, extraction)

    assert block_count == 0
    assert '## Text recovered from images' not in markdown
    assert '## Images present but not interpreted' in markdown
    assert f'asset `figure` (2048 bytes) — status `extracted`, OCR `{ocr_status.value}`' in markdown


@pytest.mark.parametrize('ocr_text', [None, ''])
def test_assemble_requires_nonempty_text_for_a_successful_ocr_block(ocr_text):
    conversion = make_conversion(ConversionStatus.SUCCEEDED, '  Body  \n')
    extraction = ExtractionResult(
        level_used=ExtractionLevel.OCR,
        images=[make_image('empty-ocr', 1, OcrStatus.SUCCEEDED, ocr_text)],
    )

    assert pipeline._assemble(conversion, extraction) == ('Body\n', 0)


@pytest.mark.parametrize(
    ('status', 'error', 'expected_warning'),
    [
        (ConversionStatus.FAILED, 'Malformed PDF', 'Malformed PDF'),
        (ConversionStatus.UNSUPPORTED, None, 'conversion did not succeed'),
    ],
)
def test_process_document_stops_at_normalization_on_conversion_failure(
    boundaries, status, error, expected_warning,
):
    converter, extract = boundaries
    conversion = make_conversion(status, error=error)
    converter.convert.return_value = conversion

    result = pipeline.process_document(DOCUMENT, mime_type=PDF_MIME, converter=converter)

    converter.convert.assert_called_once_with(DOCUMENT, mime_type=PDF_MIME)
    extract.assert_not_called()
    assert result.conversion is conversion
    assert result.extraction.level_used == ExtractionLevel.NORMALIZE
    assert result.extraction.tables == []
    assert result.extraction.images == []
    assert result.canonical_markdown is None
    assert (result.table_count, result.image_count, result.ocr_block_count) == (0, 0, 0)
    assert result.warnings == [expected_warning]
    assert result.ok is False


@pytest.mark.parametrize(
    ('images', 'error', 'expected_warning'),
    [
        ([], None, 'no usable text'),
        ([make_image('scan', 1, OcrStatus.NO_TEXT_FOUND)], 'No normalized text', 'No normalized text'),
    ],
    ids=['no-images', 'unreadable-image'],
)
def test_process_document_empty_conversion_without_ocr_returns_no_artifact(
    boundaries, images, error, expected_warning,
):
    converter, extract = boundaries
    conversion = make_conversion(ConversionStatus.EMPTY, error=error)
    extraction = ExtractionResult(level_used=ExtractionLevel.OCR, images=images)
    converter.convert.return_value = conversion
    extract.return_value = extraction

    result = pipeline.process_document(DOCUMENT, converter=converter)

    extract.assert_called_once_with(DOCUMENT, mime_type=None, enable_ocr=True, ocr_languages='eng')
    assert result.conversion is conversion
    assert result.extraction is extraction
    assert result.canonical_markdown is None
    assert (result.table_count, result.image_count, result.ocr_block_count) == (0, 0, 0)
    assert result.warnings == [expected_warning]
    assert result.ok is False


def test_process_document_recovers_ocr_from_empty_conversion(boundaries):
    converter, extract = boundaries
    conversion = make_conversion(ConversionStatus.EMPTY)
    extraction = ExtractionResult(
        level_used=ExtractionLevel.OCR,
        tables=[make_table(1, []), make_table(2, [['ترنجبین', '۴۲']])],
        images=[
            make_image('unreadable', 1, OcrStatus.NO_TEXT_FOUND),
            make_image('scan', 2, OcrStatus.SUCCEEDED, 'ترنجبین ۴۲'),
        ],
        notes=['One image had no text'],
    )
    converter.convert.return_value = conversion
    extract.return_value = extraction

    result = pipeline.process_document(
        DOCUMENT, mime_type=PDF_MIME, converter=converter, ocr_languages='fas+eng',
    )

    extract.assert_called_once_with(
        DOCUMENT, mime_type=PDF_MIME, enable_ocr=True, ocr_languages='fas+eng',
    )
    assert result.conversion is conversion
    assert result.extraction is extraction
    assert (result.table_count, result.image_count, result.ocr_block_count) == (1, 2, 1)
    assert result.canonical_markdown is not None
    assert '\n\nترنجبین ۴۲\n\n*[End OCR]*' in result.canonical_markdown
    assert 'asset `unreadable`' in result.canonical_markdown
    assert result.warnings == ['One image had no text']
    result.warnings.append('Caller annotation')
    assert extraction.notes == ['One image had no text']
    assert result.ok is False


def test_process_document_preserves_normalized_table_with_ocr_disabled(boundaries, monkeypatch):
    converter, extract = boundaries
    factory = Mock(return_value=converter)
    monkeypatch.setattr(pipeline, 'default_converter', factory)
    body = '# Inventory\n\n| Ingredient | Amount |\n| --- | --- |\n| Mannitol | 42.1 |'
    converter.convert.return_value = make_conversion(ConversionStatus.SUCCEEDED, body)
    extract.return_value = ExtractionResult(level_used=ExtractionLevel.NORMALIZE)

    result = pipeline.process_document(DOCUMENT, enable_ocr=False)

    factory.assert_called_once_with()
    converter.convert.assert_called_once_with(DOCUMENT, mime_type=None)
    extract.assert_called_once_with(DOCUMENT, mime_type=None, enable_ocr=False, ocr_languages='eng')
    assert result.ok is True
    assert result.canonical_markdown == body + '\n'
    assert (result.table_count, result.image_count, result.ocr_block_count) == (0, 0, 0)
    assert result.warnings == []
