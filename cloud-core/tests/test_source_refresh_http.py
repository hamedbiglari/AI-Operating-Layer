import httpx
import pytest
from hashlib import sha256
from uuid import UUID, uuid4

from app.ingestion import url_source
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import DocumentConversionStatus, DocumentExtractionStatus
from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
from app.services import ingestion_job_service, knowledge_web_search_service, url_ingestion_service


def _mock_client(monkeypatch, handler):
    real_client = httpx.Client
    transport = httpx.MockTransport(handler)

    def factory(**kwargs):
        return real_client(transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", factory)


def test_conditional_headers_and_304_are_recorded(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(304, headers={"ETag": 'W/"v2"', "Last-Modified": "Mon, 01 Dec 2026 10:00:00 GMT"})

    _mock_client(monkeypatch, handler)
    result = url_source.fetch_url("https://example.org/item", etag='W/"v1"',
                                  last_modified="Sun, 30 Nov 2026 10:00:00 GMT")
    assert result.not_modified and result.status_code == 304 and result.content == b""
    assert result.etag == 'W/"v2"'
    assert seen[0].headers["if-none-match"] == 'W/"v1"'
    assert seen[0].headers["if-modified-since"] == "Sun, 30 Nov 2026 10:00:00 GMT"


def test_unconditional_request_omits_http_validators(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    seen = []
    _mock_client(monkeypatch, lambda request: (seen.append(request) or
        httpx.Response(200, headers={"Content-Type": "text/plain", "ETag": '"strong"'}, content=b"complete body")))
    result = url_source.fetch_url("https://example.org/item", etag='"v1"',
                                  last_modified="Mon, 01 Dec 2026 10:00:00 GMT", force_unconditional=True)
    assert result.content == b"complete body" and result.etag == '"strong"'
    assert "if-none-match" not in seen[0].headers and "if-modified-since" not in seen[0].headers


def test_redirect_does_not_forward_original_validators(monkeypatch):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(302, headers={"Location": "https://second.example/new"})
        return httpx.Response(200, headers={"Content-Type": "text/plain"}, content=b"body")

    _mock_client(monkeypatch, handler)
    result = url_source.fetch_url("https://first.example/old", etag='"validator"')
    assert result.redirects == ["https://first.example/old"]
    assert result.final_url == "https://second.example/new"
    assert seen[0].headers["if-none-match"] == '"validator"'
    assert "if-none-match" not in seen[1].headers


@pytest.mark.parametrize("status,state,retryable", [(404, "deleted", False), (403, "inaccessible", False),
                                                       (429, "failed", True), (503, "failed", True)])
def test_http_failures_keep_their_disposition(monkeypatch, status, state, retryable):
    monkeypatch.setattr(url_source, "resolve_and_validate", lambda *_: "93.184.216.34")
    _mock_client(monkeypatch, lambda request: httpx.Response(status))
    with pytest.raises(url_source.UrlRejected) as raised:
        url_source.fetch_url("https://example.org/item")
    assert raised.value.state == state
    assert raised.value.retryable is retryable
    assert raised.value.status_code == status


def test_worker_304_reuses_verified_owner_snapshot_without_creating_a_duplicate(
    monkeypatch, client, register_org, db_session,
):
    from datetime import datetime, timezone

    from app.ingestion.url_source import FetchedResource

    account = register_org()
    source = client.post("/api/v1/sources", headers=account["headers"],
                         json={"source_type": "web_page", "title": "Saved URL",
                               "url": "https://example.org/item"})
    assert source.status_code == 201, source.text
    org_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    source_id = UUID(source.json()["id"])
    text = "Previous complete extracted content with 42 kg."
    text_hash = sha256(text.encode()).hexdigest()
    document = Document(
        organization_id=org_id, source_id=source_id, title="Saved page", content=text,
        language="en", content_hash=text_hash, mime_type="text/html", file_size=256,
        extraction_status=DocumentExtractionStatus.EXTRACTED,
    )
    db_session.add(document)
    db_session.flush()
    conversion = DocumentConversion(
        organization_id=org_id, document_id=document.id, original_filename="saved.html",
        source_hash="a" * 64, source_mime_type="text/html", source_size_bytes=256,
        storage_path=None, converter_name="fixture", converter_version="1",
        conversion_options={}, conversion_status=DocumentConversionStatus.SUCCEEDED,
        output_hash=text_hash, warnings={"url_provenance": {
            "etag": '"v1"', "last_modified": "Mon, 14 Dec 2026 10:00:00 GMT",
            "retrieved_at": datetime.now(timezone.utc).isoformat(), "validation_count": 0,
        }}, processing_state="processed", is_current=True,
    )
    db_session.add(conversion)
    web_run = KnowledgeWebSearchRun(
        organization_id=org_id, owner_user_id=user_id, knowledge_object_id=UUID(
            client.post("/api/v1/knowledge", headers=account["headers"],
                        json={"canonical_name": "گندم", "object_type": "ingredient"}).json()["id"]
        ), mode="manual_update", provider="saved_urls", status="completed",
        queries=[], requested_depth=1, country="ALL", search_lang="en",
    )
    db_session.add(web_run)
    db_session.flush()
    job, created = url_ingestion_service.create_url_ingestion_job(
        db_session, organization_id=org_id, source_id=source_id, owner_user_id=user_id,
        url="https://example.org/item", title="Saved page", language="en",
    )
    assert created
    job.payload = {**job.payload, "refresh_baseline": {
        "document_id": str(document.id), "text": text_hash, "raw": "a" * 64,
        "etag": '"v1"', "last_modified": "Mon, 14 Dec 2026 10:00:00 GMT",
        "retrieved_at": datetime.now(timezone.utc).isoformat(), "validation_count": 0,
    }, "strict_exhaustive": False}
    result_row = KnowledgeWebSearchResult(
        organization_id=org_id, run_id=web_run.id, source_id=source_id,
        ingestion_job_id=job.id, url="https://example.org/item", normalized_url="https://example.org/item",
        url_hash=sha256(b"https://example.org/item").hexdigest(), position=1,
        title="Saved page", selected=True, import_status="queued",
    )
    db_session.add(result_row)
    db_session.commit()
    called = {}

    def not_modified(url, *, etag, last_modified, force_unconditional, max_bytes=10 * 1024 * 1024):
        called.update(url=url, etag=etag, last_modified=last_modified, force=force_unconditional)
        return FetchedResource(url=url, final_url=url, content=b"", content_type="text/html",
                               status_code=304, etag=etag, last_modified=last_modified,
                               not_modified=True, resolved_ip="93.184.216.34")

    monkeypatch.setattr(url_source, "fetch_url", not_modified)
    outcome = ingestion_job_service.run_ingestion_job(db_session, job_id=job.id, organization_id=org_id)
    db_session.refresh(job)
    db_session.refresh(result_row)
    db_session.refresh(conversion)

    assert outcome["status"] == "succeeded"
    assert called["etag"] == '"v1"' and called["force"] is False
    assert job.payload["result"]["not_modified"] is True
    assert knowledge_web_search_service.sync_import_status(db_session, job_id=job.id) == 1
    db_session.refresh(result_row)
    assert result_row.import_status == "succeeded"
    assert job.payload["refresh_check"]["state"] == "http_not_modified_unverified"
    assert job.payload["refresh_check"]["full_retrieval_required"] is True
    assert db_session.query(Document).filter_by(source_id=source_id).count() == 1
    assert conversion.warnings["url_provenance"]["status_code"] == 304


def test_search_import_records_full_text_and_parser_changes_for_successful_recheck(
    client, db_session, register_org,
):
    from hashlib import sha256

    from app.models.document_artifact import DocumentConversion
    from app.models.enums import DocumentConversionStatus, DocumentExtractionStatus, SyncJobStatus, SyncJobType
    from app.models.knowledge_web_search import KnowledgeWebSearchResult, KnowledgeWebSearchRun
    from app.models.source import Source
    from app.models.sync_job import SyncJob

    account = register_org()
    source_response = client.post("/api/v1/sources", headers=account["headers"], json={
        "source_type": "web_page", "title": "Refreshed page", "url": "https://example.org/stable",
    })
    assert source_response.status_code == 201, source_response.text
    source_id = UUID(source_response.json()["id"])
    organization_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    source = db_session.get(Source, source_id)
    old_text = "Safety threshold: 5 mg daily."
    new_text = "Safety threshold: 7 mg daily; children under 12 years are excluded."
    old_document = Document(
        organization_id=organization_id, source_id=source_id, title="Old snapshot", content=old_text,
        language="en", content_hash=sha256(old_text.encode()).hexdigest(), mime_type="text/html",
        file_size=100, extraction_status=DocumentExtractionStatus.EXTRACTED,
    )
    current_document = Document(
        organization_id=organization_id, source_id=source_id, title="Current snapshot", content=new_text,
        language="en", content_hash=sha256(new_text.encode()).hexdigest(), mime_type="text/html",
        file_size=120, extraction_status=DocumentExtractionStatus.EXTRACTED,
    )
    db_session.add_all([old_document, current_document])
    db_session.flush()
    old_conversion = DocumentConversion(
        organization_id=organization_id, document_id=old_document.id, original_filename="old.html",
        source_hash="a" * 64, source_mime_type="text/html", source_size_bytes=100,
        converter_name="fixture-parser", converter_version="1", conversion_options={},
        conversion_status=DocumentConversionStatus.SUCCEEDED, output_hash=old_document.content_hash,
        processing_state="processed", is_current=True,
    )
    db_session.add(old_conversion)
    db_session.flush()
    old_conversion.is_current = False
    current_conversion = DocumentConversion(
        organization_id=organization_id, document_id=current_document.id, original_filename="current.html",
        source_hash="b" * 64, source_mime_type="text/html", source_size_bytes=120,
        converter_name="fixture-parser", converter_version="2", conversion_options={"mode": "complete"},
        conversion_status=DocumentConversionStatus.SUCCEEDED, output_hash=current_document.content_hash,
        processing_state="processed", is_current=True,
    )
    db_session.add(current_conversion)
    knowledge_response = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": "Daily safety guidance", "object_type": "topic",
    })
    assert knowledge_response.status_code == 201
    run = KnowledgeWebSearchRun(
        organization_id=organization_id, owner_user_id=user_id,
        knowledge_object_id=UUID(knowledge_response.json()["id"]), mode="manual_update",
        provider="saved_urls", status="completed", queries=[], requested_depth=1,
        country="ALL", search_lang="en",
    )
    db_session.add(run)
    job = SyncJob(
        organization_id=organization_id, owner_user_id=user_id, site_id=None, document_id=current_document.id,
        job_type=SyncJobType.DOCUMENT_INGESTION, status=SyncJobStatus.SUCCEEDED,
        idempotency_key="refresh-test-" + uuid4().hex,
        payload={
            "refresh_baseline": {
                "document_id": str(old_document.id), "text": old_document.content_hash,
                "raw": "a" * 64, "parser": {"name": "fixture-parser", "version": "1", "options": {}},
            },
            "result": {"document_id": str(current_document.id)},
            "http_validation": {"status_code": 200, "etag": '"same"'},
        },
    )
    db_session.add(job)
    db_session.flush()
    result = KnowledgeWebSearchResult(
        organization_id=organization_id, run_id=run.id, source_id=source.id, ingestion_job_id=job.id,
        url="https://example.org/stable", normalized_url="https://example.org/stable",
        url_hash=sha256(b"https://example.org/stable").hexdigest(), position=1,
        title="Refreshed page", selected=True, import_status="queued",
    )
    db_session.add(result)
    db_session.flush()

    assert knowledge_web_search_service.sync_import_status(db_session, job_id=job.id) == 1
    assert result.import_status == "succeeded" and result.import_error is None
    assert job.payload["refresh_check"]["state"] == "text_changed"
    paragraph_diff = job.payload["refresh_check"]["text_components"]["paragraph"]
    assert paragraph_diff["modified"][0]["before"]["text"] == old_text
    assert paragraph_diff["modified"][0]["after"]["text"] == new_text
    assert job.payload["refresh_check"]["parser_changed"] is True
    assert job.payload["refresh_check"]["http_validation"]["etag"] == '"same"'
