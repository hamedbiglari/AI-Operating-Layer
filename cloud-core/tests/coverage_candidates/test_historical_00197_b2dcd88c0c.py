from __future__ import annotations

import logging
import uuid

import pytest
from fastapi import HTTPException

from app.api.v1 import document_intelligence
from app.api.v1.document_intelligence import ReprocessRequest, reprocess


class _FakeSession:
    def __init__(self) -> None:
        self.events: list[str] = []

    def commit(self) -> None:
        self.events.append("commit")


class _FakeDocument:
    def __init__(self) -> None:
        self.source_id = uuid.uuid4()


class _FakeConversion:
    def __init__(self) -> None:
        self.id = uuid.uuid4()
        self.source_hash = "a" * 64


class _FakeJob:
    def __init__(self, payload: dict | None) -> None:
        self.id = uuid.uuid4()
        self.payload = payload


class _FakeUser:
    def __init__(self) -> None:
        self.id = uuid.uuid4()
        self.organization_id = uuid.uuid4()


def _install_service_fakes(monkeypatch, *, job_payload: dict | None = None):
    db = _FakeSession()
    document = _FakeDocument()
    conversion = _FakeConversion()
    job = _FakeJob(job_payload)
    user = _FakeUser()
    document_id = uuid.uuid4()
    calls: dict[str, list[dict]] = {
        "document": [],
        "conversion": [],
        "job": [],
    }

    monkeypatch.setattr(document_intelligence, "registry", lambda: ["local", "mathpix"])

    def _get_document(*args, **kwargs):
        calls["document"].append(kwargs)
        return document

    def _create_conversion(*args, **kwargs):
        calls["conversion"].append(kwargs)
        return conversion

    def _create_job(*args, **kwargs):
        calls["job"].append(kwargs)
        return job, None

    monkeypatch.setattr(document_intelligence.document_service, "get_document_or_404", _get_document)
    monkeypatch.setattr(
        document_intelligence.ingestion_service,
        "create_reprocess_conversion",
        _create_conversion,
    )
    monkeypatch.setattr(
        document_intelligence.ingestion_job_service,
        "create_ingestion_job",
        _create_job,
    )

    return db, document, conversion, job, user, document_id, calls


def test_reprocess_rejects_unknown_providers_before_document_lookup(monkeypatch):
    monkeypatch.setattr(document_intelligence, "registry", lambda: ["local", "mathpix"])

    def _unexpected_lookup(*args, **kwargs):
        raise AssertionError("document lookup must not run for unknown providers")

    monkeypatch.setattr(
        document_intelligence.document_service,
        "get_document_or_404",
        _unexpected_lookup,
    )

    db = _FakeSession()
    user = _FakeUser()

    with pytest.raises(HTTPException) as exc_info:
        reprocess(
            document_id=uuid.uuid4(),
            body=ReprocessRequest(providers=["not-a-real-provider"]),
            user=user,
            db=db,
        )

    exc = exc_info.value
    assert exc.status_code == 422
    assert "Unknown provider(s)" in exc.detail
    assert "not-a-real-provider" in exc.detail
    assert db.events == []


def test_reprocess_persists_providers_and_survives_enqueue_failure(
    monkeypatch, caplog
):
    db, document, conversion, job, user, document_id, calls = _install_service_fakes(
        monkeypatch,
        job_payload={"existing": "value"},
    )
    enqueued: list[str] = []
    events: list[str] = []

    def _fail_delay(job_id: str) -> None:
        enqueued.append(job_id)
        events.append("delay")
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(document_intelligence.ingest_document_job, "delay", _fail_delay)

    original_commit = db.commit

    def _commit() -> None:
        events.append("commit")
        original_commit()

    db.commit = _commit  # type: ignore[method-assign]

    with caplog.at_level(
        logging.WARNING, logger="app.api.v1.document_intelligence"
    ):
        response = reprocess(
            document_id=document_id,
            body=ReprocessRequest(providers=["local"]),
            user=user,
            db=db,
        )

    assert response == {
        "job_id": str(job.id),
        "conversion_id": str(conversion.id),
        "status_url": f"/api/v1/documents/ingestion-jobs/{job.id}",
        "note": "The current extraction remains in force until this one succeeds.",
    }
    assert calls["document"] == [
        {
            "document_id": document_id,
            "organization_id": user.organization_id,
            "user_id": user.id,
        }
    ]
    assert calls["conversion"] == [
        {
            "organization_id": user.organization_id,
            "document_id": document_id,
            "actor_user_id": user.id,
            "trigger": "reprocess",
        }
    ]
    assert calls["job"][0]["source_id"] == document.source_id
    assert calls["job"][0]["conversion_id"] == conversion.id
    assert calls["job"][0]["source_hash"] == conversion.source_hash
    assert calls["job"][0]["idempotency_key"] == f"reprocess:{conversion.id}"
    assert job.payload == {"existing": "value", "providers": ["local"]}
    assert enqueued == [str(job.id)]
    assert events == ["commit", "delay"]
    assert db.events == ["commit"]
    assert "reprocess enqueue failed" in caplog.text
    assert str(job.id) in caplog.text
    assert "broker unavailable" in caplog.text


def test_reprocess_without_providers_does_not_add_provider_payload(monkeypatch):
    db, document, conversion, job, user, document_id, calls = _install_service_fakes(
        monkeypatch,
        job_payload=None,
    )
    enqueued: list[str] = []
    monkeypatch.setattr(
        document_intelligence.ingest_document_job,
        "delay",
        lambda job_id: enqueued.append(job_id),
    )

    response = reprocess(
        document_id=document_id,
        body=ReprocessRequest(),
        user=user,
        db=db,
    )

    assert response["job_id"] == str(job.id)
    assert response["conversion_id"] == str(conversion.id)
    assert job.payload is None
    assert enqueued == [str(job.id)]
    assert db.events == ["commit"]
    assert calls["job"][0]["source_id"] == document.source_id
