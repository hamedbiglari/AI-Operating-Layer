from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import knowledge_transfer_job_service as service


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _Session:
    def __init__(self, scalar_values, result_rows):
        self._scalar_values = iter(scalar_values)
        self._result_rows = iter(result_rows)
        self.statements = []

    def scalar(self, _statement):
        return next(self._scalar_values)

    def execute(self, _statement):
        self.statements.append(str(_statement))
        return _Rows(next(self._result_rows))


def test_extraction_reads_document_elements_when_document_content_is_empty(monkeypatch):
    organization_id, topic_id = uuid4(), uuid4()
    source_id, document_id, element_id = uuid4(), uuid4(), uuid4()
    document = SimpleNamespace(
        id=document_id, organization_id=organization_id, source_id=source_id,
        title="Scanned study", content="", content_hash=None, language=None,
    )
    source = SimpleNamespace(id=source_id, title="Study source", owner_user_id=uuid4())
    topic = SimpleNamespace(id=topic_id, canonical_name="Study topic")
    conversion = SimpleNamespace(id=uuid4(), output_hash="conversion-hash")
    element = SimpleNamespace(
        id=element_id, text="The study reports a measurable result.", normalized_text=None,
        page=3, element_type="paragraph", method="ocr", confidence=0.91,
        reading_order=1,
    )
    session = _Session([document, source, conversion], [[element], [], []])
    captured = {}
    monkeypatch.setattr(service, "get_knowledge_object_or_404", lambda *_a, **_k: topic)

    def create_job(_db, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(id=uuid4()), True

    monkeypatch.setattr(service.ai_job_service, "create_job", create_job)

    job, created, item_count = service.create_document_extraction_job(
        session, organization_id=organization_id, user_id=source.owner_user_id, document_id=document_id,
        knowledge_object_id=topic_id, policy_id=uuid4(),
    )

    assert created is True
    assert item_count == 1
    assert job.id is not None
    prompt = captured["items"][0]["prompt"]
    assert "The study reports a measurable result." in prompt
    assert str(element_id) in prompt
    assert any("merged_into_entity_id IS NULL" in statement for statement in session.statements)


def test_empty_document_elements_fall_back_to_stored_document_text():
    conversion = SimpleNamespace(id=uuid4(), output_hash="conversion-hash")
    empty_element = SimpleNamespace(
        id=uuid4(), text="  ", normalized_text=None, page=1,
        element_type="paragraph", method="ocr", confidence=None, reading_order=1,
    )
    session = _Session([conversion], [[empty_element]])
    document = SimpleNamespace(id=uuid4(), content="Stored text is available.")

    segments, conversion_id, output_hash = service._segments(
        session, document=document, organization_id=uuid4(),
    )

    assert [segment["text"] for segment in segments] == ["Stored text is available."]
    assert conversion_id == conversion.id
    assert output_hash == conversion.output_hash


def test_normalized_element_text_is_used_when_raw_text_is_blank():
    conversion = SimpleNamespace(id=uuid4(), output_hash="conversion-hash")
    element = SimpleNamespace(
        id=uuid4(), text="  ", normalized_text="Normalized element text.", page=2,
        element_type="paragraph", method="ocr", confidence=0.8, reading_order=1,
    )
    session = _Session([conversion], [[element]])
    document = SimpleNamespace(id=uuid4(), content="Stored fallback text.")

    segments, _, _ = service._segments(session, document=document, organization_id=uuid4())

    assert [segment["text"] for segment in segments] == ["Normalized element text."]


def test_extraction_rejects_documents_without_any_stored_text(monkeypatch):
    organization_id, topic_id = uuid4(), uuid4()
    source_id, document_id = uuid4(), uuid4()
    document = SimpleNamespace(
        id=document_id, organization_id=organization_id, source_id=source_id,
        title="Empty document", content="", content_hash=None,
    )
    source = SimpleNamespace(id=source_id, title="Empty source", owner_user_id=uuid4())
    topic = SimpleNamespace(id=topic_id, canonical_name="Study topic")
    conversion = SimpleNamespace(id=uuid4(), output_hash="empty-conversion")
    empty_element = SimpleNamespace(
        id=uuid4(), text="", normalized_text=None, page=None,
        element_type="paragraph", method="ocr", confidence=None, reading_order=1,
    )
    session = _Session([document, source, conversion], [[empty_element]])
    monkeypatch.setattr(service, "get_knowledge_object_or_404", lambda *_a, **_k: topic)
    monkeypatch.setattr(
        service.ai_job_service, "create_job",
        lambda *_a, **_k: pytest.fail("an empty document must not create a job"),
    )

    with pytest.raises(HTTPException) as exc:
        service.create_document_extraction_job(
            session, organization_id=organization_id, user_id=source.owner_user_id, document_id=document_id,
            knowledge_object_id=topic_id, policy_id=uuid4(),
        )

    assert exc.value.status_code == 409
