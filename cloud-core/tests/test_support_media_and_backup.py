"""Offline contracts for inbound support files and portable account exports."""
import base64
import hashlib
import json
import uuid
from decimal import Decimal
from io import BytesIO
from uuid import UUID
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from app.models.user import User
from app.services import account_backup_service as backup
from app.services import support_channel_service as channels


@pytest.fixture
def transport(monkeypatch):
    metadata = Mock()
    download = Mock(return_value=(b"file", "text/plain"))
    monkeypatch.setattr(channels, "_secret", lambda name: "fixture")
    monkeypatch.setattr(channels, "_provider_get_json", metadata)
    monkeypatch.setattr(channels, "_download_provider_bytes", download)
    return metadata, download


@pytest.mark.parametrize("size", [0, -1, "invalid", 5 * 1024 * 1024 + 1])
def test_telegram_refuses_invalid_sizes_before_downloading(transport, size):
    metadata, download = transport
    metadata.return_value = {"ok": True, "result": {"file_path": "docs/a.txt", "file_size": size}}
    with pytest.raises(channels.ChannelDeliveryError) as exc:
        channels.download_telegram_media({"document": {"file_id": "abc"}})
    assert exc.value.blocked
    download.assert_not_called()


def test_telegram_picks_largest_photo_and_preserves_media_type(transport):
    metadata, download = transport
    metadata.return_value = {"ok": True, "result": {"file_path": "photos/full.jpg", "file_size": 4}}
    photo = channels.download_telegram_media({
        "message_id": 7, "photo": [{"file_size": 4, "file_id": "full"}, {"file_size": 2, "file_id": "small"}],
    })
    assert metadata.call_args.args[0].endswith("file_id=full")
    assert download.call_args.args[0].endswith("/photos/full.jpg")
    assert photo == {"data": b"file", "filename": "telegram-photo-7.jpg", "content_type": "image/jpeg"}


def test_whatsapp_refreshes_expired_url_once_and_checks_digest(transport):
    metadata, download = transport
    digest = base64.b64encode(hashlib.sha256(b"file").digest()).decode()
    metadata.side_effect = [{"url": "old"}, {"url": "fresh", "sha256": digest, "filename": "docs/a.txt"}]
    download.side_effect = [channels.ChannelDeliveryError("(HTTP 404)"), (b"file", "text/plain")]
    result = channels.download_whatsapp_media({"type": "document", "document": {"id": "abc"}})
    assert result == {"data": b"file", "filename": "a.txt", "content_type": "text/plain"}
    assert [call.args[0] for call in download.call_args_list] == ["old", "fresh"]
    assert metadata.call_count == 2


def test_whatsapp_corruption_is_not_retried(transport):
    metadata, download = transport
    metadata.return_value = {"url": "media", "sha256": hashlib.sha256(b"original").hexdigest()}
    with pytest.raises(channels.ChannelDeliveryError, match="integrity") as exc:
        channels.download_whatsapp_media({"type": "audio", "audio": {"id": "voice"}})
    assert exc.value.blocked
    download.assert_called_once()


def test_export_omits_nested_credentials_and_preserves_precision():
    row = {"items": [{"api_key": "private", "storage_path": "local", "cost": Decimal("0.000010")}],
           "data": memoryview(b"abc"), "refresh_token": "private"}
    assert backup._safe(row) == {"items": [{"cost": "0.000010"}], "data": {"encoding": "base64", "data": "YWJj"}}


@pytest.mark.parametrize("name,reason", [
    ("../data.json", "unsafe"), ("records.json", "manifest is missing"),
    ("/absolute.json", "unsafe"), ("data\\records.json", "unsafe"),
])
def test_invalid_archive_is_rejected_before_any_database_access(name, reason):
    archive = BytesIO()
    # Windows ZipFile normalizes backslashes on write. Preserve the wire
    # spelling in both ZIP headers to exercise archives from other hosts.
    encoded = name.replace("\\", "/")
    with ZipFile(archive, "w") as output:
        output.writestr(encoded, "{}")
    payload = archive.getvalue().replace(encoded.encode(), name.encode())
    with pytest.raises(backup.BackupRestoreError, match=reason):
        backup.restore_account_backup(None, None, payload)


def test_backup_round_trip_keeps_identity_and_rejects_other_account(db_session, register_org):
    first, second = register_org(), register_org()
    owner = db_session.get(User, UUID(first["user"]["id"]))
    other = db_session.get(User, UUID(second["user"]["id"]))
    output = BytesIO()
    manifest = backup.build_account_backup(db_session, owner, output)
    assert manifest["user_id"] == str(owner.id)
    with ZipFile(output) as archive:
        user = json.loads(archive.read("records/users.jsonl"))
        assert user["id"] == str(owner.id)
        assert "password_hash" not in user
        assert all(str(other.id).encode() not in archive.read(name) for name in archive.namelist())
    with pytest.raises(backup.BackupRestoreError, match="exact existing account"):
        backup.restore_account_backup(db_session, other, output.getvalue())
    owner.name = "Current name"
    db_session.flush()
    for _ in range(2):
        result = backup.restore_account_backup(db_session, owner, output.getvalue())
        assert result["strategy"] == "merge"
        assert result["billing_and_identity_restored"] is False
        db_session.refresh(owner)
        assert owner.name == "Current name"


def test_backup_restores_an_owned_knowledge_subgraph_without_identity_or_billing(db_session, client, register_org):
    from sqlalchemy import delete, select

    from app.models.knowledge_object import KnowledgeObject
    from app.models.knowledge_version import KnowledgeVersion

    account = register_org()
    owner = db_session.get(User, UUID(account["user"]["id"]))
    created = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": "Personal archive topic", "object_type": "topic",
        "description": "A private knowledge record.",
    })
    assert created.status_code == 201, created.text
    knowledge_id = UUID(created.json()["id"])
    archive = BytesIO()
    manifest = backup.build_account_backup(db_session, owner, archive)
    assert manifest["tables"]["knowledge_objects"] == 1
    with ZipFile(BytesIO(archive.getvalue())) as zipped:
        records = [json.loads(line) for line in zipped.read("records/knowledge_objects.jsonl").decode().splitlines()]
        assert records[0]["owner_user_id"] == str(owner.id)
        assert "password_hash" not in records[0]

    db_session.execute(delete(KnowledgeVersion).where(KnowledgeVersion.knowledge_object_id == knowledge_id))
    db_session.execute(delete(KnowledgeObject).where(KnowledgeObject.id == knowledge_id))
    db_session.flush()
    assert db_session.get(KnowledgeObject, knowledge_id) is None
    restored = backup.restore_account_backup(db_session, owner, archive.getvalue())
    assert restored["strategy"] == "merge" and restored["records_restored"] >= 2
    assert restored["billing_and_identity_restored"] is False
    recovered = db_session.get(KnowledgeObject, knowledge_id)
    versions = db_session.scalars(select(KnowledgeVersion).where(
        KnowledgeVersion.knowledge_object_id == knowledge_id,
    )).all()
    assert recovered.canonical_name == "Personal archive topic"
    assert len(versions) == 1 and versions[0].snapshot["canonical_name"] == recovered.canonical_name


def test_backup_restore_rehydrates_source_conversion_and_original_bytes_for_the_same_owner(
    db_session, client, register_org, monkeypatch, tmp_path,
):
    from sqlalchemy import delete

    import app.ingestion.storage as storage
    from app.ingestion.storage import OriginalSourceStore
    from app.models.document import Document
    from app.models.document_artifact import DocumentConversion
    from app.models.enums import DocumentConversionStatus, DocumentExtractionStatus
    from app.models.knowledge_object import KnowledgeObject
    from app.models.knowledge_version import KnowledgeVersion
    from app.models.source import Source

    account = register_org()
    owner = db_session.get(User, UUID(account["user"]["id"]))
    store = OriginalSourceStore(root=tmp_path / "private originals")
    monkeypatch.setattr(storage, "_store", store)
    source_response = client.post("/api/v1/sources", headers=account["headers"], json={
        "source_type": "user_upload", "title": "Portable original source",
    })
    assert source_response.status_code == 201, source_response.text
    source_id = UUID(source_response.json()["id"])
    original_bytes = b"Original document bytes, preserved exactly for owner restore."
    stored = store.put(
        organization_id=owner.organization_id, owner_user_id=owner.id,
        data=original_bytes, filename="evidence.txt",
    )
    text = "The review rate is 17 mg per 5 mL, except in children under 12 years."
    document = Document(
        organization_id=owner.organization_id, source_id=source_id,
        title="Portable document", content=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(), language="en",
        mime_type="text/plain", file_size=len(original_bytes), storage_path=stored.storage_path,
        extraction_status=DocumentExtractionStatus.EXTRACTED,
    )
    db_session.add(document)
    db_session.flush()
    conversion = DocumentConversion(
        organization_id=owner.organization_id, document_id=document.id,
        original_filename="evidence.txt", source_hash=stored.source_hash,
        source_mime_type="text/plain", source_size_bytes=len(original_bytes),
        storage_path=stored.storage_path, converter_name="fixture-parser", converter_version="1",
        conversion_options={}, conversion_status=DocumentConversionStatus.SUCCEEDED,
        output_hash=document.content_hash, processing_state="processed", is_current=True,
    )
    db_session.add(conversion)
    topic_response = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": "Portable source topic", "object_type": "topic",
        "description": "A knowledge record tied to this account archive.",
    })
    assert topic_response.status_code == 201
    topic_id = UUID(topic_response.json()["id"])
    db_session.flush()

    archive = BytesIO()
    manifest = backup.build_account_backup(db_session, owner, archive)
    assert manifest["tables"]["sources"] == 1
    assert manifest["tables"]["documents"] == 1
    assert manifest["original_files"][0]["document_id"] == str(document.id)
    with ZipFile(BytesIO(archive.getvalue())) as zipped:
        original_path = manifest["original_files"][0]["archive_path"]
        assert zipped.read(original_path) == original_bytes

    document_id, conversion_id = document.id, conversion.id
    db_session.execute(delete(DocumentConversion).where(DocumentConversion.id == conversion_id))
    db_session.execute(delete(Document).where(Document.id == document_id))
    db_session.execute(delete(Source).where(Source.id == source_id))
    db_session.execute(delete(KnowledgeVersion).where(KnowledgeVersion.knowledge_object_id == topic_id))
    db_session.execute(delete(KnowledgeObject).where(KnowledgeObject.id == topic_id))
    db_session.flush()
    db_session.expire_all()
    assert db_session.get(Document, document_id) is None
    assert db_session.get(Source, source_id) is None

    with ZipFile(BytesIO(archive.getvalue())) as zipped:
        members = {name: zipped.read(name) for name in zipped.namelist()}
    inconsistent_manifest = json.loads(members["manifest.json"])
    inconsistent_manifest["original_files"][0]["conversion_id"] = str(uuid.uuid4())
    inconsistent_members = {**members, "manifest.json": json.dumps(inconsistent_manifest).encode()}
    inconsistent_archive = BytesIO()
    with ZipFile(inconsistent_archive, "w") as rewritten:
        for name, value in inconsistent_members.items():
            rewritten.writestr(name, value)
    with pytest.raises(backup.BackupRestoreError, match="does not match its archived document records"):
        backup.restore_account_backup(db_session, owner, inconsistent_archive.getvalue())
    assert db_session.get(Source, source_id) is None

    tampered_original = bytearray(members[original_path])
    tampered_original[0] ^= 1
    members[original_path] = bytes(tampered_original)
    tampered_archive = BytesIO()
    with ZipFile(tampered_archive, "w") as rewritten:
        for name, value in members.items():
            rewritten.writestr(name, value)
    with pytest.raises(backup.BackupRestoreError, match="failed its size or SHA-256 check"):
        backup.restore_account_backup(db_session, owner, tampered_archive.getvalue())
    assert db_session.get(Source, source_id) is None

    restored = backup.restore_account_backup(db_session, owner, archive.getvalue())
    assert restored["original_files_restored"] == 1
    recovered_document = db_session.get(Document, document_id)
    recovered_conversion = db_session.get(DocumentConversion, conversion_id)
    assert recovered_document.content == text and recovered_document.storage_path
    assert recovered_conversion.is_current is True
    assert store.get_for_owner(
        organization_id=owner.organization_id, owner_user_id=owner.id,
        storage_path=recovered_conversion.storage_path,
    )[0] == original_bytes
    assert db_session.get(KnowledgeObject, topic_id).canonical_name == "Portable source topic"


def test_backup_restore_skips_document_relinked_to_another_accounts_source(db_session, client, register_org):
    import json

    from app.models.document import Document
    from app.models.source import Source

    owner, other = register_org(), register_org()
    owner_source = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "user_upload", "title": "Owner source",
    })
    foreign_source = client.post("/api/v1/sources", headers=other["headers"], json={
        "source_type": "user_upload", "title": "Another account's source",
    })
    assert owner_source.status_code == foreign_source.status_code == 201
    document_response = client.post(
        f"/api/v1/documents?source_id={owner_source.json()['id']}", headers=owner["headers"],
        json={"title": "Owner document", "content": "Private owner evidence."},
    )
    assert document_response.status_code == 201, document_response.text
    owner_id = UUID(owner["user"]["id"])
    account_user = db_session.get(User, owner_id)
    archive = BytesIO()
    backup.build_account_backup(db_session, account_user, archive)

    with ZipFile(BytesIO(archive.getvalue())) as original:
        members = {name: original.read(name) for name in original.namelist()}
    document_rows = [json.loads(line) for line in members["records/documents.jsonl"].decode().splitlines()]
    saved_row = next(row for row in document_rows if row["id"] == document_response.json()["id"])
    saved_row["source_id"] = foreign_source.json()["id"]
    members["records/documents.jsonl"] = "\n".join(json.dumps(row) for row in document_rows).encode()
    tampered = BytesIO()
    with ZipFile(tampered, "w") as rewritten:
        for name, value in members.items():
            rewritten.writestr(name, value)

    restored = backup.restore_account_backup(db_session, account_user, tampered.getvalue())
    assert restored["strategy"] == "merge" and restored["records_skipped"] >= 1
    document = db_session.get(Document, UUID(document_response.json()["id"]))
    assert document.content == "Private owner evidence."
    assert document.source_id == UUID(owner_source.json()["id"])
    assert document.source_id != UUID(foreign_source.json()["id"])
    assert db_session.get(Source, document.source_id).owner_user_id == owner_id


def test_backup_restore_anonymizes_cross_account_message_authors(db_session, register_org):
    from datetime import datetime, timezone

    from app.models.support_ticket import SupportTicket, SupportTicketMessage

    owner, other = register_org(), register_org()
    owner_user = db_session.get(User, UUID(owner["user"]["id"]))
    other_user_id = UUID(other["user"]["id"])
    ticket = SupportTicket(
        organization_id=owner_user.organization_id, user_id=owner_user.id,
        subject="Private support thread", category="technical", priority="normal",
        status="open", language="en", last_message_at=datetime.now(timezone.utc),
    )
    db_session.add(ticket)
    db_session.flush()
    message = SupportTicketMessage(
        organization_id=owner_user.organization_id, ticket_id=ticket.id,
        author_user_id=owner_user.id, author_kind="user", source="dashboard", body="Private support content.",
    )
    db_session.add(message)
    db_session.flush()
    archive = BytesIO()
    backup.build_account_backup(db_session, owner_user, archive)

    with ZipFile(BytesIO(archive.getvalue())) as original:
        members = {name: original.read(name) for name in original.namelist()}
    message_rows = [json.loads(line) for line in members["records/support_ticket_messages.jsonl"].decode().splitlines()]
    saved_message = next(row for row in message_rows if row["id"] == str(message.id))
    saved_message["author_user_id"] = str(other_user_id)
    members["records/support_ticket_messages.jsonl"] = "\n".join(json.dumps(row) for row in message_rows).encode()
    tampered = BytesIO()
    with ZipFile(tampered, "w") as rewritten:
        for name, value in members.items():
            rewritten.writestr(name, value)

    result = backup.restore_account_backup(db_session, owner_user, tampered.getvalue())
    assert result["strategy"] == "merge"
    db_session.refresh(message)
    assert message.author_user_id is None
    assert message.body == "Private support content."


@pytest.mark.parametrize("kind,reason", [
    ("invalid_zip", "not a valid account backup ZIP"),
    ("invalid_manifest", "manifest is invalid"),
    ("missing_identity_records", "missing its account identity records"),
    ("wrong_identity", "exact existing account"),
    ("sensitive_record", "unsupported or sensitive fields"),
    ("invalid_record_json", "contains invalid JSON"),
    ("duplicate_primary_key", "repeats a primary key"),
    ("duplicate_filename", "duplicate file names"),
])
@pytest.mark.filterwarnings("ignore:Duplicate name.*:UserWarning")
def test_restore_rejects_malformed_or_unsafe_archives_before_writing(db_session, register_org, kind, reason):
    account = register_org()
    user = User(id=UUID(account["user"]["id"]), organization_id=UUID(account["organization"]["id"]))
    manifest = {
        "format": "AIOL-account-backup-v1", "user_id": str(user.id),
        "organization_id": str(user.organization_id),
    }
    archive_data = b"not zip bytes"
    if kind != "invalid_zip":
        archive = BytesIO()
        with ZipFile(archive, "w") as zipped:
            if kind == "invalid_manifest":
                zipped.writestr("manifest.json", b"not json")
            else:
                if kind == "wrong_identity":
                    manifest["user_id"] = str(uuid.uuid4())
                zipped.writestr("manifest.json", json.dumps(manifest))
                if kind == "sensitive_record":
                    zipped.writestr("records/users.jsonl", json.dumps({
                        "id": str(user.id), "organization_id": str(user.organization_id),
                        "password_hash": "must-not-import",
                    }))
                elif kind == "invalid_record_json":
                    zipped.writestr("records/knowledge_objects.jsonl", "{bad json")
                elif kind == "duplicate_primary_key":
                    row = json.dumps({"id": str(uuid.uuid4())})
                    zipped.writestr("records/knowledge_objects.jsonl", row + "\n" + row)
                elif kind == "duplicate_filename":
                    zipped.writestr("README.txt", "first")
                    zipped.writestr("README.txt", "second")
        archive_data = archive.getvalue()
    with pytest.raises(backup.BackupRestoreError, match=reason):
        backup.restore_account_backup(db_session, user, archive_data)
