"""Private support-ticket attachment lifecycle, tenancy and admin auditing."""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

import pytest

from app.models.audit_log import AuditLog
from app.models.platform_admin import PlatformAdmin
from app.models.support_ticket import SupportTicketAttachment
from app.services.support_attachment_storage import SupportAttachmentStore


@pytest.fixture
def support_store(tmp_path, monkeypatch):
    from app.services import support_attachment_storage

    store = SupportAttachmentStore(tmp_path / "private-support-files")
    monkeypatch.setattr(support_attachment_storage, "_store", store)
    return store


def _ticket(client, org):
    response = client.post(
        "/api/v1/support/tickets",
        headers=org["headers"],
        json={
            "subject": "Attachment support request",
            "category": "technical",
            "priority": "normal",
            "language": "en",
            "message": "Please review this file.",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _upload(client, headers, ticket_id, name="source.txt", data=b"private source"):
    return client.post(
        f"/api/v1/support/tickets/{ticket_id}/attachments",
        headers=headers,
        files={"file": (name, data, "text/plain")},
    )


def test_owner_can_attach_and_download_private_file(client, register_org, support_store):
    org = register_org()
    ticket = _ticket(client, org)
    uploaded = _upload(client, org["headers"], ticket["id"], "evidence.txt", b"owner-private-bytes")
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]

    # A pending upload is not addressable as a downloadable message attachment.
    pending = client.get(
        f"/api/v1/support/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=org["headers"],
    )
    assert pending.status_code == 404

    sent = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=org["headers"],
        json={"body": "", "attachment_ids": [attachment_id]},
    )
    assert sent.status_code == 201, sent.text
    assert sent.json()["body"] and len(sent.json()["attachments"]) == 1
    backup = client.get("/api/v1/users/me/backup.zip", headers=org["headers"])
    assert backup.status_code == 200
    with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
        rows = [json.loads(line) for line in archive.read(
            "records/support_ticket_attachments.jsonl"
        ).decode("utf-8").splitlines()]
        saved = next(row for row in rows if row["id"] == attachment_id)
        assert "storage_path" not in saved
        assert archive.read(f"support_attachments/{attachment_id}.bin") == b"owner-private-bytes"
        manifest = json.loads(archive.read("manifest.json"))
        assert any(item["attachment_id"] == attachment_id for item in manifest["support_attachment_files"])
    metadata = sent.json()["attachments"][0]
    assert metadata["filename"] == "evidence.txt"
    assert metadata["byte_size"] == len(b"owner-private-bytes")

    transcript = client.get(f"/api/v1/support/tickets/{ticket['id']}", headers=org["headers"])
    assert transcript.status_code == 200, transcript.text
    assert transcript.json()["messages"][-1]["attachments"][0]["id"] == attachment_id

    downloaded = client.get(
        f"/api/v1{metadata['download_url']}",
        headers=org["headers"],
    )
    assert downloaded.status_code == 200
    assert downloaded.content == b"owner-private-bytes"
    assert downloaded.headers["content-type"] == "application/octet-stream"
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.headers["cache-control"] == "private, no-store"
    assert downloaded.headers["content-disposition"].startswith('attachment; filename="evidence.txt"')

    deleted = client.delete(f"/api/v1/support/tickets/{ticket['id']}", headers=org["headers"])
    assert deleted.status_code == 204
    with pytest.raises(FileNotFoundError):
        support_store.get(
            organization_id=uuid.UUID(org["organization"]["id"]),
            owner_user_id=uuid.UUID(org["user"]["id"]),
            attachment_id=uuid.UUID(attachment_id),
        )


def test_account_restore_replaces_corrupted_attachment_bytes_from_verified_archive(
    client, register_org, support_store,
):
    import hashlib

    org = register_org()
    ticket = _ticket(client, org)
    original = b"verified support attachment bytes"
    uploaded = _upload(client, org["headers"], ticket["id"], "support-proof.txt", original)
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uuid.UUID(uploaded.json()["id"])
    attached = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages", headers=org["headers"],
        json={"body": "Uploaded the requested source.", "attachment_ids": [str(attachment_id)]},
    )
    assert attached.status_code == 201, attached.text

    exported = client.get("/api/v1/users/me/backup.zip", headers=org["headers"])
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as original_archive:
        archived_members = {name: original_archive.read(name) for name in original_archive.namelist()}
    attachment_path = f"support_attachments/{attachment_id}.bin"
    tampered_bytes = bytearray(archived_members[attachment_path])
    tampered_bytes[0] ^= 1
    archived_members[attachment_path] = bytes(tampered_bytes)
    tampered_archive = io.BytesIO()
    with zipfile.ZipFile(tampered_archive, "w") as rewritten:
        for name, value in archived_members.items():
            rewritten.writestr(name, value)
    rejected = client.post(
        "/api/v1/users/me/backup/restore", headers=org["headers"],
        files={"file": ("tampered-backup.zip", tampered_archive.getvalue(), "application/zip")},
    )
    assert rejected.status_code == 422 and "failed its size or SHA-256 check" in rejected.text

    support_store.put(
        organization_id=uuid.UUID(org["organization"]["id"]),
        owner_user_id=uuid.UUID(org["user"]["id"]),
        attachment_id=attachment_id,
        data=b"corrupted replacement bytes",
    )
    assert support_store.get(
        organization_id=uuid.UUID(org["organization"]["id"]),
        owner_user_id=uuid.UUID(org["user"]["id"]), attachment_id=attachment_id,
    ) != original

    mismatch = client.post(
        "/api/v1/users/me/backup/restore", headers=org["headers"],
        files={"file": ("support-backup.zip", exported.content, "application/zip")},
    )
    assert mismatch.status_code == 422 and "already contains different bytes" in mismatch.text
    corrupted = support_store.get(
        organization_id=uuid.UUID(org["organization"]["id"]),
        owner_user_id=uuid.UUID(org["user"]["id"]), attachment_id=attachment_id,
    )
    assert corrupted == b"corrupted replacement bytes"

    assert support_store.delete(
        organization_id=uuid.UUID(org["organization"]["id"]),
        owner_user_id=uuid.UUID(org["user"]["id"]), attachment_id=attachment_id,
    ) is True
    restored = client.post(
        "/api/v1/users/me/backup/restore", headers=org["headers"],
        files={"file": ("support-backup.zip", exported.content, "application/zip")},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["support_attachments_restored"] == 1
    restored_bytes = support_store.get(
        organization_id=uuid.UUID(org["organization"]["id"]),
        owner_user_id=uuid.UUID(org["user"]["id"]), attachment_id=attachment_id,
    )
    assert restored_bytes == original
    assert hashlib.sha256(restored_bytes).hexdigest() == hashlib.sha256(original).hexdigest()


def test_attachment_download_is_ticket_scoped_and_admin_access_is_audited(
    client, db_session, register_org, support_store,
):
    owner = register_org()
    admin = register_org()
    ticket = _ticket(client, owner)
    uploaded = _upload(client, owner["headers"], ticket["id"])
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]
    sent = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=owner["headers"],
        json={"body": "See attached.", "attachment_ids": [attachment_id]},
    )
    assert sent.status_code == 201, sent.text

    db_session.add(PlatformAdmin(
        user_id=uuid.UUID(admin["user"]["id"]),
        organization_id=uuid.UUID(admin["organization"]["id"]),
    ))
    db_session.flush()
    admin_download = client.get(
        f"/api/v1/admin/support/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=admin["headers"],
    )
    assert admin_download.status_code == 200
    assert admin_download.content == b"private source"
    audit = db_session.scalar(select(AuditLog).where(
        AuditLog.action == "support_ticket.attachment_downloaded_by_platform_admin",
        AuditLog.resource_id == uuid.UUID(attachment_id),
    ))
    assert audit is not None
    assert audit.user_id == uuid.UUID(admin["user"]["id"])

    stranger = register_org()
    assert client.get(
        f"/api/v1/support/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=stranger["headers"],
    ).status_code == 404



def test_platform_admin_can_upload_and_send_private_ticket_attachment(
    client, db_session, register_org, support_store,
):
    owner = register_org()
    admin = register_org()
    ticket = _ticket(client, owner)
    db_session.add(PlatformAdmin(
        user_id=uuid.UUID(admin["user"]["id"]),
        organization_id=uuid.UUID(admin["organization"]["id"]),
    ))
    db_session.flush()

    uploaded = client.post(
        f"/api/v1/admin/support/tickets/{ticket['id']}/attachments",
        headers=admin["headers"],
        files={"file": ("reply.txt", b"admin-reply-file", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]

    sent = client.post(
        f"/api/v1/admin/support/tickets/{ticket['id']}/messages",
        headers=admin["headers"],
        json={"body": "", "attachment_ids": [attachment_id]},
    )
    assert sent.status_code == 201, sent.text
    assert len(sent.json()["attachments"]) == 1

    downloaded = client.get(
        f"/api/v1/support/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=owner["headers"],
    )
    assert downloaded.status_code == 200
    assert downloaded.content == b"admin-reply-file"



def test_pending_upload_is_expirable_removable_and_not_attachable_after_expiry(
    client, db_session, register_org, support_store,
):
    org = register_org()
    ticket = _ticket(client, org)
    uploaded = _upload(client, org["headers"], ticket["id"])
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uuid.UUID(uploaded.json()["id"])
    row = db_session.get(SupportTicketAttachment, attachment_id)
    assert row is not None and row.message_id is None and row.expires_at is not None

    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.flush()
    rejected = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=org["headers"],
        json={"body": "", "attachment_ids": [str(attachment_id)]},
    )
    assert rejected.status_code == 422

    removed = client.delete(
        f"/api/v1/support/tickets/{ticket['id']}/attachments/{attachment_id}",
        headers=org["headers"],
    )
    assert removed.status_code == 204
    assert db_session.get(SupportTicketAttachment, attachment_id) is None


def test_upload_limits_and_message_validation(client, register_org, support_store):
    org = register_org()
    ticket = _ticket(client, org)
    empty = _upload(client, org["headers"], ticket["id"], "empty.txt", b"")
    assert empty.status_code == 422
    oversized = _upload(client, org["headers"], ticket["id"], "large.bin", b"x" * (5 * 1024 * 1024 + 1))
    assert oversized.status_code == 413

    blank = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=org["headers"],
        json={"body": "   ", "attachment_ids": []},
    )
    assert blank.status_code == 422

    too_many = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=org["headers"],
        json={"body": "", "attachment_ids": [str(uuid.uuid4()) for _ in range(6)]},
    )
    assert too_many.status_code == 422

    pending = _upload(client, org["headers"], ticket["id"], "once.txt", b"single attachment")
    assert pending.status_code == 201
    duplicate = client.post(
        f"/api/v1/support/tickets/{ticket['id']}/messages",
        headers=org["headers"],
        json={"body": "", "attachment_ids": [pending.json()["id"], pending.json()["id"]]},
    )
    assert duplicate.status_code == 422 and "included once" in duplicate.text


def test_upload_from_another_ticket_cannot_be_attached(client, register_org, support_store):
    owner = register_org()
    other = register_org()
    ticket = _ticket(client, owner)
    other_ticket = _ticket(client, other)
    uploaded = _upload(client, owner["headers"], ticket["id"])
    assert uploaded.status_code == 201, uploaded.text

    denied = client.post(
        f"/api/v1/support/tickets/{other_ticket['id']}/messages",
        headers=other["headers"],
        json={"body": "", "attachment_ids": [uploaded.json()["id"]]},
    )
    assert denied.status_code == 422



def test_retention_worker_removes_expired_private_files_and_rows(
    client, db_session, register_org, support_store, monkeypatch,
):
    org = register_org()
    ticket = _ticket(client, org)
    uploaded = _upload(client, org["headers"], ticket["id"])
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uuid.UUID(uploaded.json()["id"])
    row = db_session.get(SupportTicketAttachment, attachment_id)
    # The worker compares expiry with PostgreSQL's transaction timestamp.
    row.expires_at = db_session.scalar(select(func.now())) - timedelta(seconds=1)
    db_session.flush()

    from app.workers import tasks

    class SharedSession:
        def __enter__(self):
            return db_session

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(tasks, "SessionLocal", lambda: SharedSession())
    assert tasks.purge_expired_support_ticket_attachments.run() == 1
    assert db_session.get(SupportTicketAttachment, attachment_id) is None
    with pytest.raises(FileNotFoundError):
        support_store.get(
            organization_id=uuid.UUID(org["organization"]["id"]),
            owner_user_id=uuid.UUID(org["user"]["id"]),
            attachment_id=attachment_id,
        )


def test_recovery_worker_resolves_staged_publications(
    db_session, support_store, tmp_path, monkeypatch,
):
    from app.ingestion import storage as ingestion_storage
    from app.workers import tasks

    source_store = ingestion_storage.OriginalSourceStore(tmp_path / "sources")
    monkeypatch.setattr(ingestion_storage, "_store", source_store)

    staging = support_store._staging_directory(create=True)
    op_id = uuid.uuid4()
    name = support_store._staging_name(
        op_id, uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), created=True
    )
    (staging / name).write_bytes(b"orphan-staged-bytes")

    class SharedSession:
        def __enter__(self):
            return db_session

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(tasks, "SessionLocal", lambda: SharedSession())
    result = tasks.recover_support_attachment_publications.run()
    assert result["removed"] == 1
    assert result["published"] == 0
    assert not list(staging.glob("*.stage"))

def test_upload_storage_unavailable_returns_503(
    client, register_org, support_store, monkeypatch,
):
    org = register_org()
    ticket = _ticket(client, org)

    def boom(**kwargs):
        raise OSError("storage down")

    monkeypatch.setattr(support_store, "restore_transactionally", boom)
    response = _upload(client, org["headers"], ticket["id"])
    assert response.status_code == 503


def test_upload_commit_failure_compensates_and_rolls_back(
    client, register_org, support_store, monkeypatch,
):
    from app.api.v1 import support as support_api

    org = register_org()
    ticket = _ticket(client, org)
    monkeypatch.setattr(
        support_api,
        "record_audit_log",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit failed")),
    )
    with pytest.raises(RuntimeError):
        _upload(client, org["headers"], ticket["id"])
    root = support_store._root.resolve()
    assert not list(root.rglob("*.stage"))
    assert not list(root.rglob("*.bin"))