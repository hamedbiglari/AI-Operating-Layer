from hashlib import sha256
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.ingestion.converter import ConversionResult, ConversionStatus
from app.ingestion.extractors import ExtractedTable, ExtractionLevel, ExtractionResult
from app.ingestion.pipeline import PipelineResult
from app.models.document import Document
from app.models.document_artifact import DocumentConversion, DocumentTable
from app.models.enums import (
    DocumentConversionStatus,
    DocumentExtractionLevel,
    DocumentExtractionStatus,
)
from app.models.organization import Organization
from app.models.source import Source
from app.models.user import User
from app.services import ingestion_service


ORIGINAL = b'Example retained document\n'
LEGACY_PATH = 'legacy/example.txt'
OWNER_PATH = 'owners/example.txt'


@pytest.fixture
def pending_conversion(db_session):
    token = uuid4().hex
    organization = Organization(name='Conversion test', slug=f'conversion-{token}')
    db_session.add(organization)
    db_session.flush()
    owner = User(
        organization_id=organization.id,
        email=f'{token}@example.invalid',
        name='Source owner',
    )
    db_session.add(owner)
    db_session.flush()
    source = Source(
        organization_id=organization.id,
        owner_user_id=owner.id,
        source_type='user_upload',
        title='Retained source',
    )
    db_session.add(source)
    db_session.flush()
    document = Document(
        organization_id=organization.id,
        source_id=source.id,
        title='Retained document',
        mime_type='application/octet-stream',
        file_size=len(ORIGINAL),
        extraction_status=DocumentExtractionStatus.PENDING,
    )
    db_session.add(document)
    db_session.flush()
    conversion = DocumentConversion(
        organization_id=organization.id,
        document_id=document.id,
        original_filename='example.txt',
        source_hash=sha256(ORIGINAL).hexdigest(),
        source_size_bytes=len(ORIGINAL),
        storage_path=LEGACY_PATH,
        converter_name='fixture',
        converter_version='1',
        conversion_status=DocumentConversionStatus.PENDING,
        extraction_level=DocumentExtractionLevel.NORMALIZE,
        is_current=True,
    )
    db_session.add(conversion)
    db_session.flush()
    return source, document, conversion


@pytest.mark.parametrize('condition', ['foreign-conversion', 'missing-document', 'ownerless', 'no-path'])
def test_pending_conversion_rejects_invalid_input_before_storage(
    db_session, pending_conversion, monkeypatch, condition,
):
    source, document, conversion = pending_conversion
    organization_id = conversion.organization_id
    document_id = document.id
    if condition == 'foreign-conversion':
        foreign_org = Organization(name='Other tenant', slug=f'other-{uuid4().hex}')
        db_session.add(foreign_org)
        db_session.flush()
        organization_id = foreign_org.id
        error = ValueError
        message = f'conversion {conversion.id} not found for this organization'
    elif condition == 'missing-document':
        document_id = uuid4()
        error = ValueError
        message = f'conversion {conversion.id} not found for this organization'
    elif condition == 'ownerless':
        source.owner_user_id = None
        error = PermissionError
        message = 'Source has no verified owner; refusing to read original bytes.'
    else:
        conversion.storage_path = None
        error = FileNotFoundError
        message = f'conversion {conversion.id} has no retained original path'
    db_session.flush()
    expected_path = conversion.storage_path
    get_store = Mock(side_effect=AssertionError('Invalid input reached storage'))
    monkeypatch.setattr(ingestion_service, 'get_store', get_store)

    with pytest.raises(error) as exc_info:
        ingestion_service.process_pending_conversion(
            db_session,
            organization_id=organization_id,
            document_id=document_id,
            conversion_id=conversion.id,
        )

    assert str(exc_info.value) == message
    get_store.assert_not_called()
    db_session.refresh(document)
    db_session.refresh(conversion)
    assert document.content is None
    assert document.extraction_status == DocumentExtractionStatus.PENDING
    assert conversion.conversion_status == DocumentConversionStatus.PENDING
    assert conversion.storage_path == expected_path


def test_provider_crash_preserves_legacy_output_and_owner_storage_path(
    db_session, pending_conversion, monkeypatch, tmp_path,
):
    source, document, conversion = pending_conversion
    markdown = '# Legacy extraction'
    empty_table = ExtractedTable(
        page_number=1, row_count=0, column_count=1, headers=['Item'], rows=[],
        markdown='| Item |', strategy='lines', confidence=0.9,
    )
    populated_table = ExtractedTable(
        page_number=2, row_count=1, column_count=1, headers=['Item'],
        rows=[['Example']], markdown='| Item |\n| --- |\n| Example |',
        strategy='lines', confidence=0.9,
    )
    pipeline_result = PipelineResult(
        conversion=ConversionResult(
            status=ConversionStatus.SUCCEEDED,
            markdown=markdown,
            converter_name='fixture',
            converter_version='1',
            source_hash=sha256(ORIGINAL).hexdigest(),
            source_size_bytes=len(ORIGINAL),
            source_mime_type='text/plain',
            output_size_bytes=len(markdown.encode()),
            duration_seconds=0.01,
        ),
        extraction=ExtractionResult(
            level_used=ExtractionLevel.STRUCTURE,
            tables=[empty_table, populated_table],
            page_count=2,
        ),
        canonical_markdown=markdown,
        table_count=2,
    )
    store = Mock(spec_set=['get_for_owner'])
    store.get_for_owner.return_value = (ORIGINAL, OWNER_PATH)
    monkeypatch.setattr(ingestion_service, 'get_store', lambda: store)
    monkeypatch.setattr(ingestion_service.tempfile, 'gettempdir', lambda: str(tmp_path))
    converter = object()
    monkeypatch.setattr(ingestion_service, 'default_converter', lambda: converter)

    def process(path, *, mime_type, converter, enable_ocr, ocr_languages):
        assert path.read_bytes() == ORIGINAL
        assert path.suffix == '.txt'
        return pipeline_result

    pipeline = Mock(side_effect=process)
    provider_run = Mock(side_effect=RuntimeError('synthetic provider failure'))
    monkeypatch.setattr(ingestion_service, 'process_document', pipeline)
    monkeypatch.setattr(ingestion_service.orchestrator, 'run', provider_run)

    result = ingestion_service.process_pending_conversion(
        db_session,
        organization_id=document.organization_id,
        document_id=document.id,
        conversion_id=conversion.id,
        enable_ocr=False,
        ocr_languages='eng+fas',
        providers=['markitdown'],
    )

    store.get_for_owner.assert_called_once_with(
        organization_id=document.organization_id,
        owner_user_id=source.owner_user_id,
        storage_path=LEGACY_PATH,
    )
    quarantined = pipeline.call_args.args[0]
    pipeline.assert_called_once_with(
        quarantined, mime_type=None, converter=converter,
        enable_ocr=False, ocr_languages='eng+fas',
    )
    provider_run.assert_called_once_with(
        quarantined, options={'ocr_languages': 'eng+fas'}, order=['markitdown'],
    )
    assert not quarantined.parent.exists()

    db_session.refresh(document)
    db_session.refresh(conversion)
    assert conversion.storage_path == OWNER_PATH
    assert conversion.conversion_status == DocumentConversionStatus.SUCCEEDED
    assert document.content == markdown
    assert document.mime_type == 'text/markdown'
    assert document.extraction_status == DocumentExtractionStatus.EXTRACTED
    assert document.content_hash == conversion.output_hash == sha256(markdown.encode()).hexdigest()
    assert result['processing_state'] == conversion.processing_state == 'needs_review'
    assert result['needs_review'] is True
    assert conversion.needs_review is True
    assert result['review_reasons'] == conversion.review_reasons == [
        'canonical_extraction_crashed:RuntimeError',
        'canonical_representation_unavailable',
    ]
    tables = db_session.scalars(
        select(DocumentTable).where(DocumentTable.conversion_id == conversion.id)
    ).all()
    assert [(table.page_number, table.row_count, table.rows) for table in tables] == [
        (2, 1, [['Example']]),
    ]
