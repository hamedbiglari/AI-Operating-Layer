import hashlib
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.api.v1 import documents as documents_api
from app.ingestion import storage
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.security import rate_limit


ORIGINAL = b'First line.\nSecond line.\n'
SOURCE_HASH = hashlib.sha256(ORIGINAL).hexdigest()


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Replace the suite's Redis-backed reset with the application's no-Redis path.
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def original_store(monkeypatch, tmp_path):
    store = storage.OriginalSourceStore(root=tmp_path / 'sources')
    monkeypatch.setattr(storage, '_store', store)
    return store


@pytest.fixture
def owned_source(client, register_org, db_session):
    org = register_org()
    response = client.post(
        '/api/v1/sources',
        json={'source_type': 'scientific_paper', 'title': 'Original retention source'},
        headers=org['headers'],
    )
    assert response.status_code == 201, response.text
    source = db_session.get(Source, UUID(response.json()['id']))
    assert source is not None
    assert source.owner_user_id is not None
    return org['headers'], source


@pytest.fixture
def original_document(client, owned_source):
    headers, source = owned_source
    response = client.post(
        '/api/v1/documents',
        params={'source_id': str(source.id)},
        json={'title': 'Original retention document'},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return headers, source, UUID(response.json()['id'])


def _seed_conversion(db_session, source, document_id, storage_path):
    conversion = DocumentConversion(
        organization_id=source.organization_id,
        document_id=document_id,
        original_filename='original.txt',
        source_hash=SOURCE_HASH,
        source_size_bytes=len(ORIGINAL),
        source_mime_type='text/plain',
        storage_path=storage_path,
        converter_name='test',
        converter_version='1',
    )
    db_session.add(conversion)
    db_session.commit()
    return conversion


def _assert_not_found(response, message):
    assert response.status_code == 404, response.text
    assert response.json()['error'] == {'code': 'NOT_FOUND', 'message': message}


@pytest.mark.parametrize('has_conversion', [False, True], ids=['no-conversion', 'null-path'])
def test_original_requires_retained_storage_path(
    client, db_session, original_document, original_store, has_conversion
):
    headers, source, document_id = original_document
    if has_conversion:
        _seed_conversion(db_session, source, document_id, None)

    response = client.get(f'/api/v1/documents/{document_id}/original', headers=headers)

    _assert_not_found(response, 'No retained original exists for this document.')


def test_original_refuses_document_with_ownerless_source(
    client, db_session, original_document, original_store
):
    headers, source, document_id = original_document
    stored = original_store.put(
        organization_id=source.organization_id,
        owner_user_id=source.owner_user_id,
        data=ORIGINAL,
        filename='original.txt',
    )
    conversion = _seed_conversion(db_session, source, document_id, stored.storage_path)
    source.owner_user_id = None
    db_session.commit()

    response = client.get(f'/api/v1/documents/{document_id}/original', headers=headers)

    _assert_not_found(response, 'Document not found')
    db_session.refresh(conversion)
    assert conversion.storage_path == stored.storage_path
    assert Path(stored.storage_path).read_bytes() == ORIGINAL


def test_original_rejects_ownerless_source_returned_by_source_service(
    client, db_session, original_document, original_store, monkeypatch
):
    headers, source, document_id = original_document
    stored = original_store.put(
        organization_id=source.organization_id,
        owner_user_id=source.owner_user_id,
        data=ORIGINAL,
        filename='original.txt',
    )
    conversion = _seed_conversion(db_session, source, document_id, stored.storage_path)

    # Keep the database source owned so the document lookup succeeds, then make
    # the source service return an ownerless source to exercise the endpoint's
    # defensive ownership check.
    monkeypatch.setattr(
        documents_api.source_service,
        'get_source_or_404',
        lambda *args, **kwargs: SimpleNamespace(owner_user_id=None),
    )

    response = client.get(f'/api/v1/documents/{document_id}/original', headers=headers)

    _assert_not_found(response, 'The retained original is no longer available.')
    db_session.refresh(conversion)
    assert conversion.storage_path == stored.storage_path
    assert Path(stored.storage_path).read_bytes() == ORIGINAL


def test_original_reports_missing_file_without_rewriting_conversion(
    client, db_session, original_document, original_store
):
    headers, source, document_id = original_document
    stored = original_store.put(
        organization_id=source.organization_id,
        owner_user_id=source.owner_user_id,
        data=ORIGINAL,
        filename='original.txt',
    )
    conversion = _seed_conversion(db_session, source, document_id, stored.storage_path)
    Path(stored.storage_path).unlink()

    response = client.get(f'/api/v1/documents/{document_id}/original', headers=headers)

    _assert_not_found(response, 'The retained original is no longer available.')
    db_session.refresh(conversion)
    assert conversion.storage_path == stored.storage_path


def test_original_migrates_legacy_path_and_downloads_from_owner_storage(
    client, db_session, original_document, original_store
):
    headers, source, document_id = original_document
    tenant_root = original_store.root / str(source.organization_id)
    hash_path = Path(SOURCE_HASH[:2]) / f'{SOURCE_HASH}.txt'
    legacy_path = tenant_root / hash_path
    expected_path = tenant_root / f'user_{source.owner_user_id}' / hash_path
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(ORIGINAL)
    conversion = _seed_conversion(db_session, source, document_id, str(legacy_path))
    url = f'/api/v1/documents/{document_id}/original'

    first = client.get(url, headers=headers)

    assert first.status_code == 200, first.text
    assert first.content == ORIGINAL
    assert first.headers['content-type'].split(';')[0] == 'text/plain'
    assert first.headers['content-disposition'] == f'attachment; filename="{SOURCE_HASH[:16]}"'
    assert first.headers['x-content-type-options'] == 'nosniff'
    db_session.refresh(conversion)
    assert Path(conversion.storage_path).resolve() == expected_path.resolve()
    assert expected_path.read_bytes() == ORIGINAL

    legacy_path.unlink(missing_ok=True)
    second = client.get(url, headers=headers)
    assert second.status_code == 200, second.text
    assert second.content == ORIGINAL
    db_session.refresh(conversion)
    assert Path(conversion.storage_path).resolve() == expected_path.resolve()


@pytest.mark.parametrize(
    ('payload', 'filename', 'form', 'status_code', 'message'),
    [
        (ORIGINAL, 'original.txt', {'ocr_languages': 'english'}, 422, 'OCR languages'),
        (b'', 'original.txt', {}, 422, 'File is empty'),
        (ORIGINAL, 'original', {}, 422, 'File has no extension'),
        (ORIGINAL, 'original.exe', {}, 415, 'is not accepted'),
        (ORIGINAL, 'original.pdf', {}, 422, 'File content does not match'),
    ],
)
def test_upload_rejects_invalid_input_without_persisting(
    client, db_session, owned_source, original_store, payload, filename, form, status_code, message
):
    headers, source = owned_source
    counts = [
        select(func.count()).select_from(model).where(model.organization_id == source.organization_id)
        for model in (Document, DocumentConversion, SyncJob)
    ]
    before = [db_session.scalar(query) for query in counts]

    response = client.post(
        '/api/v1/documents/upload',
        headers=headers,
        data={'source_id': str(source.id), **form},
        files={'file': (filename, payload, 'application/octet-stream')},
    )

    assert response.status_code == status_code, response.text
    assert message in response.json()['error']['message']
    assert [db_session.scalar(query) for query in counts] == before
    assert not any(path.is_file() for path in original_store.root.rglob('*'))
