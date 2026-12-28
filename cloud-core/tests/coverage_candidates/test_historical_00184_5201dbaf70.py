from uuid import UUID

from fastapi.testclient import TestClient

from app.models.document import Document
from app.models.enums import DocumentExtractionStatus


def _create_document(
    client: TestClient,
    headers: dict,
    *,
    title: str = "Original Document",
    content: str = "Original document content for update regression coverage.",
) -> dict:
    source_response = client.post(
        "/api/v1/sources",
        json={"source_type": "website", "title": "Update Test Source"},
        headers=headers,
    )
    assert source_response.status_code in (200, 201), source_response.text
    source = source_response.json()

    document_response = client.post(
        f"/api/v1/documents?source_id={source['id']}",
        json={"title": title, "content": content},
        headers=headers,
    )
    assert document_response.status_code in (200, 201), document_response.text
    return document_response.json()


def _persisted_document(db_session, document_id: str) -> Document:
    db_session.expire_all()
    document = db_session.get(Document, UUID(document_id))
    assert document is not None
    return document


def test_update_document_metadata_without_content_preserves_content_and_version(
    client: TestClient,
    register_org,
    db_session,
) -> None:
    org = register_org()
    created = _create_document(client, org["headers"])
    before = _persisted_document(db_session, created["id"])

    original_content = before.content
    original_content_hash = before.content_hash
    original_file_size = before.file_size
    original_version = before.version

    response = client.patch(
        f"/api/v1/documents/{created['id']}",
        json={
            "title": "Updated Document Title",
            "language": "fr",
            "extraction_status": "failed",
        },
        headers=org["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Updated Document Title"
    assert body["language"] == "fr"
    assert body["extraction_status"] == "failed"

    persisted = _persisted_document(db_session, created["id"])
    assert persisted.title == "Updated Document Title"
    assert persisted.language == "fr"
    assert persisted.extraction_status == DocumentExtractionStatus.FAILED
    assert persisted.content == original_content
    assert persisted.content_hash == original_content_hash
    assert persisted.file_size == original_file_size
    assert persisted.version == original_version


def test_update_document_title_only_preserves_unrelated_fields(
    client: TestClient,
    register_org,
    db_session,
) -> None:
    org = register_org()
    created = _create_document(client, org["headers"])
    before = _persisted_document(db_session, created["id"])

    original_content = before.content
    original_language = before.language
    original_extraction_status = before.extraction_status
    original_version = before.version

    response = client.patch(
        f"/api/v1/documents/{created['id']}",
        json={"title": "Renamed Document"},
        headers=org["headers"],
    )

    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Renamed Document"

    persisted = _persisted_document(db_session, created["id"])
    assert persisted.title == "Renamed Document"
    assert persisted.content == original_content
    assert persisted.language == original_language
    assert persisted.extraction_status == original_extraction_status
    assert persisted.version == original_version
