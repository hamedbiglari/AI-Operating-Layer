'''Regression tests for fetch_and_ingest_url 304 snapshot validation paths.'''

from types import SimpleNamespace
from uuid import UUID

import pytest

from app.ingestion.storage import OriginalSourceStore, set_store
from app.ingestion.url_source import UrlRejected
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.services.url_ingestion_service import fetch_and_ingest_url


@pytest.fixture(autouse=True)
def temp_store(tmp_path):
    set_store(OriginalSourceStore(root=tmp_path / 'sources'))
    yield
    set_store(OriginalSourceStore())


def _create_source(client, headers):
    response = client.post(
        '/api/v1/sources',
        json={'source_type': 'web_page', 'title': 'Web'},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()['id']


def _upload_document(client, headers, source_id):
    response = client.post(
        '/api/v1/documents/upload',
        data={'source_id': source_id},
        files={
            'file': (
                'cached.html',
                b'<html>cached body</html>',
                'application/octet-stream',
            )
        },
        headers=headers,
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body['document_id'] and body['conversion_id'] and body['job_id']
    return body


def _set_document_content(db_session, document_id, content):
    document = db_session.get(Document, UUID(document_id))
    assert document is not None
    document.content = content
    db_session.commit()


def _set_refresh_baseline(db_session, job_id, document_id):
    job = db_session.get(SyncJob, UUID(job_id))
    assert job is not None
    job.payload = {'refresh_baseline': {'document_id': str(document_id)}}
    db_session.commit()


def _not_modified_resource():
    return SimpleNamespace(
        not_modified=True,
        final_url='https://example.com/final',
        redirects=['https://example.com/redirect'],
        etag='"v2"',
        last_modified='Wed, 24 Dec 2026 00:00:00 GMT',
        cache_control='max-age=60',
        retrieved_at='2026-12-24T00:00:00Z',
        resolved_ip='93.184.216.34',
        content=b'',
        status_code=304,
        content_type='text/html',
    )


def test_not_modified_without_verified_snapshot_is_permanent_failure(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    source_id = _create_source(client, org['headers'])
    source = db_session.get(Source, UUID(source_id))
    assert source is not None

    monkeypatch.setattr(
        'app.ingestion.url_source.fetch_url',
        lambda *args, **kwargs: _not_modified_resource(),
    )

    with pytest.raises(UrlRejected) as exc:
        fetch_and_ingest_url(
            db_session,
            organization_id=source.organization_id,
            source_id=source.id,
            owner_user_id=source.owner_user_id,
            url='https://example.com/article',
        )

    assert 'without a verified local snapshot' in str(exc.value)


def test_not_modified_rejects_unreadable_snapshot(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    source_id = _create_source(client, org['headers'])
    source = db_session.get(Source, UUID(source_id))
    assert source is not None

    uploaded = _upload_document(client, org['headers'], source_id)
    _set_document_content(db_session, uploaded['document_id'], '   ')
    _set_refresh_baseline(db_session, uploaded['job_id'], uploaded['document_id'])

    monkeypatch.setattr(
        'app.ingestion.url_source.fetch_url',
        lambda *args, **kwargs: _not_modified_resource(),
    )

    with pytest.raises(UrlRejected) as exc:
        fetch_and_ingest_url(
            db_session,
            organization_id=source.organization_id,
            source_id=source.id,
            owner_user_id=source.owner_user_id,
            url='https://example.com/article',
            sync_job_id=UUID(uploaded['job_id']),
        )

    assert 'without a readable owner-scoped snapshot' in str(exc.value)


def test_not_modified_rejects_missing_current_conversion(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    source_id = _create_source(client, org['headers'])
    source = db_session.get(Source, UUID(source_id))
    assert source is not None

    uploaded = _upload_document(client, org['headers'], source_id)
    _set_document_content(db_session, uploaded['document_id'], 'cached text')
    conversion = db_session.get(DocumentConversion, UUID(uploaded['conversion_id']))
    assert conversion is not None
    conversion.is_current = False
    db_session.commit()
    _set_refresh_baseline(db_session, uploaded['job_id'], uploaded['document_id'])

    monkeypatch.setattr(
        'app.ingestion.url_source.fetch_url',
        lambda *args, **kwargs: _not_modified_resource(),
    )

    with pytest.raises(UrlRejected) as exc:
        fetch_and_ingest_url(
            db_session,
            organization_id=source.organization_id,
            source_id=source.id,
            owner_user_id=source.owner_user_id,
            url='https://example.com/article',
            sync_job_id=UUID(uploaded['job_id']),
        )

    assert 'without a current extraction snapshot' in str(exc.value)


def test_not_modified_updates_provenance_and_returns_snapshot(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    source_id = _create_source(client, org['headers'])
    source = db_session.get(Source, UUID(source_id))
    assert source is not None

    uploaded = _upload_document(client, org['headers'], source_id)
    _set_document_content(db_session, uploaded['document_id'], 'cached text')
    _set_refresh_baseline(db_session, uploaded['job_id'], uploaded['document_id'])
    resource = _not_modified_resource()

    monkeypatch.setattr(
        'app.ingestion.url_source.fetch_url',
        lambda *args, **kwargs: resource,
    )

    result = fetch_and_ingest_url(
        db_session,
        organization_id=source.organization_id,
        source_id=source.id,
        owner_user_id=source.owner_user_id,
        url='https://example.com/article',
        sync_job_id=UUID(uploaded['job_id']),
        etag='fallback-etag',
        last_modified='fallback-last-modified',
        validation_count=3,
    )

    assert result['document_id'] == uploaded['document_id']
    assert result['conversion_id'] == uploaded['conversion_id']
    assert result['conversion_status'] == 'extracted'
    assert result['not_modified'] is True
    assert result['http_status'] == 304
    assert result['final_url'] == resource.final_url
    assert result['redirects'] == len(resource.redirects)

    conversion = db_session.get(DocumentConversion, UUID(uploaded['conversion_id']))
    assert conversion is not None
    db_session.refresh(conversion)
    provenance = conversion.warnings['url_provenance']
    assert provenance['requested_url'] == 'https://example.com/article'
    assert provenance['normalized_url'] == 'https://example.com/article'
    assert provenance['final_url'] == resource.final_url
    assert provenance['redirect_chain'] == resource.redirects
    assert provenance['status_code'] == 304
    assert provenance['etag'] == resource.etag
    assert provenance['last_modified'] == resource.last_modified
    assert provenance['cache_control'] == resource.cache_control
    assert provenance['retrieved_at'] == resource.retrieved_at
    assert provenance['validation_count'] == 3
    assert provenance['validation_result'] == 'not_modified_by_http'
    assert provenance['resolved_ip'] == resource.resolved_ip
