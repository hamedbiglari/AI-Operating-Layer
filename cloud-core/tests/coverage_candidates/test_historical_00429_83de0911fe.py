"""Regression tests for admin support document lookup scoping."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.ingestion.storage import OriginalSourceStore
from app.models.platform_admin import PlatformAdmin
from app.models.user import User


A = "/api/v1/admin"


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _target_user(db_session, account):
    return db_session.get(User, uuid.UUID(account["user"]["id"]))


def _create_support_document(client, db_session, register_org, monkeypatch, tmp_path):
    import app.api.v1.admin as admin_api
    import app.ingestion.storage as source_storage

    target = register_org()
    operator = register_org()
    _grant(db_session, operator)
    monkeypatch.setattr(source_storage, "_store", OriginalSourceStore(root=tmp_path / "private originals"))
    monkeypatch.setattr(admin_api.ingest_document_job, "delay", lambda *_: None)

    root = f"{A}/support/users/{target['user']['id']}"
    created = client.post(
        f"{root}/sources",
        headers=operator["headers"],
        json={
            "source_type": "website",
            "title": "Scoped support source",
            "url": "https://docs.example.org/scoped-source",
        },
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    uploaded = client.post(
        f"{root}/sources/{source_id}/upload",
        headers=operator["headers"],
        data={"title": "Scoped evidence", "language": "en", "ocr_languages": "eng", "enable_ocr": "false"},
        files={"file": ("evidence.txt", b"Scoped support document bytes.", "text/plain")},
    )
    assert uploaded.status_code == 202, uploaded.text
    return target, source_id, uploaded.json()["document_id"]


def test_support_document_missing_raises_404(db_session, register_org):
    import app.api.v1.admin as admin_api

    target = register_org()
    target_user = _target_user(db_session, target)

    with pytest.raises(HTTPException) as exc_info:
        admin_api._support_document(
            db_session,
            target=target_user,
            source_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Document not found."


def test_support_document_returns_document_for_target_owner(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    import app.api.v1.admin as admin_api

    target, source_id, document_id = _create_support_document(
        client, db_session, register_org, monkeypatch, tmp_path,
    )
    target_user = _target_user(db_session, target)

    document = admin_api._support_document(
        db_session,
        target=target_user,
        source_id=uuid.UUID(source_id),
        document_id=uuid.UUID(document_id),
    )

    assert str(document.id) == document_id
    assert str(document.source_id) == source_id
    assert document.organization_id == target_user.organization_id


def test_support_document_rejects_document_outside_target_owner_scope(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    import app.api.v1.admin as admin_api

    target, source_id, document_id = _create_support_document(
        client, db_session, register_org, monkeypatch, tmp_path,
    )
    other = register_org()
    other_user = _target_user(db_session, other)

    with pytest.raises(HTTPException) as exc_info:
        admin_api._support_document(
            db_session,
            target=other_user,
            source_id=uuid.UUID(source_id),
            document_id=uuid.UUID(document_id),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Document not found."


def test_support_document_rejects_wrong_source_for_existing_document(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    import app.api.v1.admin as admin_api

    target, _source_id, document_id = _create_support_document(
        client, db_session, register_org, monkeypatch, tmp_path,
    )
    target_user = _target_user(db_session, target)

    with pytest.raises(HTTPException) as exc_info:
        admin_api._support_document(
            db_session,
            target=target_user,
            source_id=uuid.uuid4(),
            document_id=uuid.UUID(document_id),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Document not found."
