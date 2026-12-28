from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.api.v1 import documents
from app.models.document import Document
from app.models.document_artifact import DocumentAsset, DocumentConversion, DocumentTable
from app.models.source import Source
from app.models.sync_job import SyncJob


@pytest.fixture
def owned_source(client, register_org, db_session):
    owner = register_org()
    response = client.post(
        '/api/v1/sources',
        json={'source_type': 'scientific_paper', 'title': 'Regression source'},
        headers=owner['headers'],
    )
    assert response.status_code == 201, response.text
    source = db_session.get(Source, UUID(response.json()['id']))
    assert source is not None
    assert source.owner_user_id is not None
    return source, owner['headers']


def test_artifacts_without_current_conversion_include_legacy_and_historical_rows(
    client, db_session, owned_source
):
    source, headers = owned_source
    document = Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title='Document with an archived extraction',
    )
    unrelated = Document(
        organization_id=source.organization_id,
        source_id=source.id,
        title='Another document in the same source',
    )
    db_session.add_all([document, unrelated])
    db_session.flush()

    historical = DocumentConversion(
        organization_id=source.organization_id,
        document_id=document.id,
        original_filename='report.txt',
        source_hash='a' * 64,
        source_size_bytes=12,
        converter_name='test',
        converter_version='1',
        is_current=False,
    )
    db_session.add(historical)
    db_session.flush()

    def add_artifacts(parent, label, position, conversion_id=None):
        table = DocumentTable(
            organization_id=source.organization_id,
            document_id=parent.id,
            conversion_id=conversion_id,
            position=position,
            row_count=1,
            column_count=1,
            headers=['Label'],
            rows=[[label]],
            markdown=f'| Label |\n| --- |\n| {label} |',
            extraction_strategy='test',
        )
        asset = DocumentAsset(
            organization_id=source.organization_id,
            document_id=parent.id,
            conversion_id=conversion_id,
            asset_id=f'{label}.png',
        )
        db_session.add_all([table, asset])
        return table, asset

    historical_table, historical_asset = add_artifacts(document, 'historical', 1, historical.id)
    legacy_table, legacy_asset = add_artifacts(document, 'legacy', 0)
    add_artifacts(unrelated, 'unrelated', 0)
    db_session.flush()

    path = f'/api/v1/documents/{document.id}/artifacts'
    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['document_id'] == str(document.id)
    assert [table['id'] for table in body['tables']] == [str(legacy_table.id), str(historical_table.id)]
    assert {asset['id'] for asset in body['assets']} == {str(legacy_asset.id), str(historical_asset.id)}

    selected = client.get(path, headers=headers, params={'conversion_id': str(historical.id)})
    assert selected.status_code == 200, selected.text
    body = selected.json()
    assert [table['id'] for table in body['tables']] == [str(historical_table.id)]
    assert [asset['id'] for asset in body['assets']] == [str(historical_asset.id)]


_TEXT = b'First line.\nSecond line.\n'


@pytest.mark.parametrize(
    ('content', 'filename', 'form', 'expected_status', 'message'),
    [
        (_TEXT, 'original.txt', {'ocr_languages': 'english'}, 422, 'OCR languages'),
        (b'', 'original.txt', {}, 422, 'File is empty'),
        (_TEXT, 'original', {}, 422, 'File has no extension'),
        (_TEXT, 'original.exe', {}, 415, 'is not accepted'),
        (_TEXT, 'original.pdf', {}, 422, 'File content does not match'),
    ],
    ids=['invalid-ocr-language', 'empty', 'no-extension', 'unsupported-extension', 'signature-mismatch'],
)
def test_upload_rejects_invalid_input_without_persisting(
    client, db_session, owned_source, monkeypatch, content, filename, form, expected_status, message
):
    source, headers = owned_source
    persist = Mock(side_effect=AssertionError('Invalid input reached source storage'))
    dispatch = Mock(side_effect=AssertionError('Invalid input reached the ingestion broker'))
    monkeypatch.setattr(documents.ingestion_service, 'persist_source_only', persist)
    monkeypatch.setattr(documents.ingest_document_job, 'delay', dispatch)

    def row_counts():
        return {
            model.__name__: db_session.scalar(
                select(func.count()).select_from(model).where(model.organization_id == source.organization_id)
            )
            for model in (Document, DocumentConversion, SyncJob)
        }

    before = row_counts()
    response = client.post(
        '/api/v1/documents/upload',
        data={'source_id': str(source.id), **form},
        files={'file': (filename, content, 'application/octet-stream')},
        headers=headers,
    )

    assert response.status_code == expected_status, response.text
    assert message in response.json()['error']['message']
    assert row_counts() == before
    persist.assert_not_called()
    dispatch.assert_not_called()
