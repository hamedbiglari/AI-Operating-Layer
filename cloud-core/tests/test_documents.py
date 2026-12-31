"""
Integration tests for Document CRUD, source ownership checks, content
hashing, and version bumping.
"""

from fastapi.testclient import TestClient


def _create_source(client: TestClient, headers: dict, title: str = "A Source") -> dict:
    return client.post(
        "/api/v1/sources",
        json={"source_type": "website", "title": title},
        headers=headers,
    ).json()


def test_create_document_under_source(client: TestClient, register_org) -> None:
    org = register_org()
    source = _create_source(client, org["headers"])

    response = client.post(
        f"/api/v1/documents?source_id={source['id']}",
        json={"title": "Doc 1", "content": "Some extracted text."},
        headers=org["headers"],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["source_id"] == source["id"]
    assert body["version"] == 1
    assert body["extraction_status"] == "pending"
    assert body["content_hash"] is not None
    assert body["file_size"] == len("Some extracted text.".encode("utf-8"))


def test_create_document_under_nonexistent_source_returns_404(
    client: TestClient, register_org
) -> None:
    org = register_org()
    response = client.post(
        "/api/v1/documents?source_id=00000000-0000-0000-0000-000000000000",
        json={"title": "Doc", "content": "x"},
        headers=org["headers"],
    )
    assert response.status_code == 404


def test_create_document_with_no_content_has_null_hash(client: TestClient, register_org) -> None:
    org = register_org()
    source = _create_source(client, org["headers"])
    response = client.post(
        f"/api/v1/documents?source_id={source['id']}",
        json={"title": "Empty Doc"},
        headers=org["headers"],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["content"] is None
    assert body["content_hash"] is None
    assert body["file_size"] is None


def test_update_content_bumps_version_and_rehashes(client: TestClient, register_org) -> None:
    org = register_org()
    source = _create_source(client, org["headers"])
    doc = client.post(
        f"/api/v1/documents?source_id={source['id']}",
        json={"title": "Doc", "content": "version one"},
        headers=org["headers"],
    ).json()
    original_hash = doc["content_hash"]

    response = client.patch(
        f"/api/v1/documents/{doc['id']}",
        json={"content": "version two, completely different"},
        headers=org["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 2
    assert body["content_hash"] != original_hash
    assert body["extraction_status"] == "pending"


def test_updating_content_deletes_stale_chunks(client: TestClient, register_org) -> None:
    org = register_org()
    source = _create_source(client, org["headers"])
    doc = client.post(
        f"/api/v1/documents?source_id={source['id']}",
        json={"title": "Doc", "content": "Original content about taranjabin."},
        headers=org["headers"],
    ).json()
    client.post(f"/api/v1/documents/{doc['id']}/process", headers=org["headers"])
    chunks_before = client.get(f"/api/v1/documents/{doc['id']}/chunks", headers=org["headers"]).json()
    assert chunks_before["total"] == 1

    client.patch(
        f"/api/v1/documents/{doc['id']}",
        json={"content": "Completely different content now."},
        headers=org["headers"],
    )
    chunks_after = client.get(f"/api/v1/documents/{doc['id']}/chunks", headers=org["headers"]).json()
    assert chunks_after["total"] == 0


def test_list_documents_filtered_by_source(client: TestClient, register_org) -> None:
    org = register_org()
    source_a = _create_source(client, org["headers"], "Source A")
    source_b = _create_source(client, org["headers"], "Source B")
    client.post(
        f"/api/v1/documents?source_id={source_a['id']}",
        json={"title": "From A"}, headers=org["headers"],
    )
    client.post(
        f"/api/v1/documents?source_id={source_b['id']}",
        json={"title": "From B"}, headers=org["headers"],
    )

    response = client.get(f"/api/v1/documents?source_id={source_a['id']}", headers=org["headers"])
    titles = [d["title"] for d in response.json()["items"]]
    assert titles == ["From A"]

    via_nested = client.get(f"/api/v1/sources/{source_a['id']}/documents", headers=org["headers"])
    assert [d["title"] for d in via_nested.json()["items"]] == ["From A"]



def test_list_document_conversions_is_scoped_filtered_and_paginated(
    client: TestClient, register_org, db_session
) -> None:
    import uuid
    from app.models.document_artifact import DocumentConversion
    from app.models.enums import DocumentConversionStatus

    org_a = register_org()
    source_a = _create_source(client, org_a["headers"], "A")
    document_a = client.post(
        f"/api/v1/documents?source_id={source_a['id']}",
        json={"title": "A document"},
        headers=org_a["headers"],
    ).json()

    org_b = register_org()
    source_b = _create_source(client, org_b["headers"], "B")
    document_b = client.post(
        f"/api/v1/documents?source_id={source_b['id']}",
        json={"title": "B document"},
        headers=org_b["headers"],
    ).json()

    def seed(org: dict, document_id: str, *, current: bool, status: DocumentConversionStatus) -> None:
        db_session.add(DocumentConversion(
            organization_id=uuid.UUID(org["organization"]["id"]),
            document_id=uuid.UUID(document_id),
            original_filename="source.pdf",
            source_hash=("a" if current else "b") * 64,
            source_size_bytes=12,
            converter_name="test",
            converter_version="1",
            conversion_status=status,
            is_current=current,
            processing_state="queued",
        ))
        db_session.flush()

    seed(org_a, document_a["id"], current=True, status=DocumentConversionStatus.PENDING)
    seed(org_a, document_a["id"], current=False, status=DocumentConversionStatus.SUCCEEDED)
    seed(org_b, document_b["id"], current=True, status=DocumentConversionStatus.PENDING)

    response = client.get(
        "/api/v1/documents/conversions",
        params={"current_only": "true", "status": "pending", "limit": 1, "offset": 0},
        headers=org_a["headers"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["document_id"] == document_a["id"]
    assert body["items"][0]["is_current"] is True

    queue = client.get(
        "/api/v1/documents/conversions",
        params={"current_only": "true", "processing_state": "queued,processing"},
        headers=org_a["headers"],
    )
    assert queue.status_code == 200, queue.text
    assert queue.json()["total"] == 1
    assert queue.json()["items"][0]["processing_state"] == "queued"

    history = client.get(
        "/api/v1/documents/conversions", headers=org_a["headers"],
        params={
            "source_id": source_a["id"], "document_id": document_a["id"],
            "processing_state": ", ,", "needs_review": "false", "status": "succeeded",
        },
    )
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["is_current"] is False
    inaccessible = client.get("/api/v1/documents/conversions", headers=org_a["headers"],
                              params={"source_id": source_b["id"], "document_id": document_b["id"]})
    assert inaccessible.status_code == 200 and inaccessible.json()["total"] == 0

    other = client.get("/api/v1/documents/conversions", headers=org_b["headers"])
    assert other.status_code == 200, other.text
    assert other.json()["total"] == 1
    assert other.json()["items"][0]["document_id"] == document_b["id"]



def test_viewer_cannot_create_document(client: TestClient, register_org) -> None:
    org = register_org()
    source = _create_source(client, org["headers"])
    client.post(
        "/api/v1/users",
        json={
            "email": "doc-viewer@example.dev", "name": "Viewer",
            "password": "supersecret123", "role": "viewer",
        },
        headers=org["headers"],
    )
    login = client.post(
        "/api/v1/auth/login",
        data={"username": "doc-viewer@example.dev", "password": "supersecret123"},
    )
    viewer_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    response = client.post(
        f"/api/v1/documents?source_id={source['id']}",
        json={"title": "Nope"},
        headers=viewer_headers,
    )
    assert response.status_code == 403
