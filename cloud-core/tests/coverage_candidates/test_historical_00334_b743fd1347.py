from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.ingestion.storage import OriginalSourceStore, set_store
from app.services import ingestion_service


PDF_BYTES = b'%PDF-1.4\n%%EOF\n'


@pytest.fixture(autouse=True)
def temp_store(tmp_path):
    set_store(OriginalSourceStore(root=tmp_path / 'sources'))
    yield
    set_store(OriginalSourceStore())


def _create_pending_conversion(
    client: TestClient, headers: dict, db_session
) -> object:
    source_response = client.post(
        '/api/v1/sources',
        json={'source_type': 'scientific_paper', 'title': 'Regression source'},
        headers=headers,
    )
    assert source_response.status_code in (200, 201), source_response.text
    source_id = source_response.json()['id']

    upload_response = client.post(
        '/api/v1/documents/upload',
        data={'source_id': source_id},
        files={'file': ('sample.pdf', PDF_BYTES, 'application/pdf')},
        headers=headers,
    )
    assert upload_response.status_code == 202, upload_response.text

    conversion_id = uuid.UUID(upload_response.json()['conversion_id'])
    conversion_model = getattr(ingestion_service, 'DocumentConversion')
    conversion = db_session.get(conversion_model, conversion_id)
    assert conversion is not None
    return conversion


def _outcome(review_reasons: list[str] | None = None) -> SimpleNamespace:
    candidate = SimpleNamespace(
        provider='markitdown',
        provider_version='1.0',
        status='succeeded',
        reason=None,
        retryable=False,
        overall=0.91,
    )
    return SimpleNamespace(
        candidates=[candidate],
        selected=candidate,
        review_reasons=list(review_reasons or []),
    )


def _cdr(**overrides) -> SimpleNamespace:
    confidence = SimpleNamespace(
        text=0.95,
        layout=0.91,
        table=0.88,
        equation=0.84,
        figure=0.80,
        overall=0.90,
    )
    data = {
        'provider': 'markitdown',
        'provider_version': '1.0',
        'config': {'mode': 'test'},
        'confidence': confidence,
        'document_class': 'scientific_paper',
        'unprocessed_pages': 0,
        'raw_outputs': {'mmd': '# extracted'},
        'page_count': 2,
        'elements': [],
        'warnings': [],
        'partially_processed': False,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_record_extraction_appends_cdr_warnings_to_existing_messages(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    conversion = _create_pending_conversion(client, org['headers'], db_session)

    conversion.warnings = {'messages': ['previous_warning']}
    db_session.flush()

    cdr = _cdr(warnings=['low_confidence_table', 'ocr_fallback'])
    ingestion_service._record_extraction(
        db_session,
        conversion=conversion,
        outcome=_outcome(),
        cdr=cdr,
        content='# extracted',
    )

    assert conversion.warnings == {
        'messages': [
            'previous_warning',
            'low_confidence_table',
            'ocr_fallback',
        ]
    }
    assert conversion.processing_state == 'processed'
    assert conversion.review_reasons == []
    assert conversion.needs_review is False


def test_record_extraction_marks_partially_processed_when_cdr_is_partial(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    conversion = _create_pending_conversion(client, org['headers'], db_session)

    conversion.warnings = None
    db_session.flush()

    cdr = _cdr(partially_processed=True, warnings=[])
    ingestion_service._record_extraction(
        db_session,
        conversion=conversion,
        outcome=_outcome(),
        cdr=cdr,
        content='# extracted',
    )

    assert conversion.processing_state == 'partially_processed'
    assert conversion.warnings is None
    assert conversion.review_reasons == []
    assert conversion.needs_review is False
