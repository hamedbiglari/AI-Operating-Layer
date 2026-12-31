"""Regression tests for platform-admin support original document retrieval."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.ingestion.storage import OriginalSourceStore
from app.models.document_artifact import DocumentConversion
from app.models.platform_admin import PlatformAdmin


A = "/api/v1/admin"


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _prepare_uploaded_document(client, db_session, register_org, monkeypatch, tmp_path):
    import app.api.v1.admin as admin_api
    import app.ingestion.storage as source_storage

    target, operator = register_org(), register_org()
    _grant(db_session, operator)

    store = OriginalSourceStore(root=tmp_path / "private originals")
    monkeypatch.setattr(source_storage, "_store", store)
    monkeypatch.setattr(admin_api.ingest_document_job, "delay", lambda *_: None)

    root = f"{A}/support/users/{target['user']['id']}"
    created = client.post(
        f"{root}/sources",
        headers=operator["headers"],
        json={
            "source_type": "website",
            "title": "Owner retained original source",
            "url": "https://docs.example.org/source",
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    uploaded = client.post(
        f"{root}/sources/{source_id}/upload",
        headers=operator["headers"],
        data={
            "title": "Stored evidence",
            "language": "en",
            "ocr_languages": "eng",
            "enable_ocr": "false",
        },
        files={"file": ("evidence.txt", b"Admin support retained original bytes.", "text/plain")},
    )
    assert uploaded.status_code == 202, uploaded.text
    return target, operator, root, source_id, uploaded.json()["document_id"], store


def _conversion_for(db_session, document_id):
    conversion = db_session.scalar(
        select(DocumentConversion).where(
            DocumentConversion.document_id == uuid.UUID(document_id),
        )
    )
    assert conversion is not None
    return conversion


def test_support_original_returns_retained_bytes(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    _target, operator, root, source_id, document_id, _store = _prepare_uploaded_document(
        client, db_session, register_org, monkeypatch, tmp_path,
    )

    response = client.get(
        f"{root}/sources/{source_id}/documents/{document_id}/original",
        headers=operator["headers"],
    )
    assert response.status_code == 200
    assert response.content == b"Admin support retained original bytes."
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in response.headers["content-disposition"]


def test_support_original_returns_404_when_no_retained_storage_path_exists(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    _target, operator, root, source_id, document_id, _store = _prepare_uploaded_document(
        client, db_session, register_org, monkeypatch, tmp_path,
    )

    conversion = _conversion_for(db_session, document_id)
    conversion.storage_path = None
    db_session.flush()

    response = client.get(
        f"{root}/sources/{source_id}/documents/{document_id}/original",
        headers=operator["headers"],
    )
    assert response.status_code == 404
    assert "No retained original exists for this document." in response.text


def test_support_original_returns_404_when_retained_file_is_missing(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    _target, operator, root, source_id, document_id, _store = _prepare_uploaded_document(
        client, db_session, register_org, monkeypatch, tmp_path,
    )

    conversion = _conversion_for(db_session, document_id)
    assert conversion.storage_path

    def _missing_get(self, **kwargs):
        raise FileNotFoundError("retained original missing")

    monkeypatch.setattr(OriginalSourceStore, "get", _missing_get)

    response = client.get(
        f"{root}/sources/{source_id}/documents/{document_id}/original",
        headers=operator["headers"],
    )
    assert response.status_code == 404
    assert "The retained original file is unavailable." in response.text
