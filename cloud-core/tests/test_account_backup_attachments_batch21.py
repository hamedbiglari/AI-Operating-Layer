"""Integration coverage for private support attachment backups."""

import hashlib
import json
from datetime import datetime, timezone
from io import BytesIO
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from sqlalchemy import delete

from app.models.user import User
from app.models.support_ticket import (
    SupportTicket,
    SupportTicketMessage,
    SupportTicketAttachment,
)
from app.services import account_backup_service as backup
from app.services.support_attachment_storage import (
    get_support_attachment_store,
)


@pytest.fixture
def attachment_context(db_session, register_org, monkeypatch, tmp_path):
    from app.services import support_attachment_storage as storage

    isolated_store = storage.SupportAttachmentStore(
        tmp_path / "private-support-attachments"
    )
    monkeypatch.setattr(storage, "_store", isolated_store)
    assert get_support_attachment_store() is isolated_store

    account = register_org()
    owner = db_session.get(User, UUID(account["user"]["id"]))

    ticket = SupportTicket(
        organization_id=owner.organization_id,
        user_id=owner.id,
        subject="Attachment backup regression",
        category="technical",
        priority="normal",
        status="open",
        language="en",
        last_message_at=datetime.now(timezone.utc),
    )
    db_session.add(ticket)
    db_session.flush()

    message = SupportTicketMessage(
        organization_id=owner.organization_id,
        ticket_id=ticket.id,
        author_user_id=owner.id,
        author_kind="user",
        source="dashboard",
        body="Private attachment evidence.",
    )
    db_session.add(message)
    db_session.flush()

    payload = b"Private support evidence " + uuid4().bytes
    attachment = SupportTicketAttachment(
        id=uuid4(),
        organization_id=owner.organization_id,
        ticket_id=ticket.id,
        message_id=message.id,
        uploaded_by_user_id=owner.id,
        filename="evidence.txt",
        content_type="text/plain",
        byte_size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        expires_at=None,
    )
    db_session.add(attachment)
    db_session.flush()

    store = get_support_attachment_store()
    location = {
        "organization_id": owner.organization_id,
        "owner_user_id": owner.id,
        "attachment_id": attachment.id,
    }

    store.put(**location, data=payload)
    assert store.get(**location) == payload

    output = BytesIO()
    manifest = backup.build_account_backup(
        db_session, owner, output
    )

    return {
        "owner": owner,
        "ticket": ticket,
        "message": message,
        "attachment": attachment,
        "payload": payload,
        "store": store,
        "location": location,
        "archive": output.getvalue(),
        "manifest": manifest,
    }


def members_of(context):
    with ZipFile(BytesIO(context["archive"])) as archive:
        return {
            name: archive.read(name)
            for name in archive.namelist()
        }


def encode_archive(members):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return output.getvalue()


def test_attachment_export_preserves_bytes_and_metadata(
    attachment_context,
):
    c = attachment_context
    entries = c["manifest"]["support_attachment_files"]

    assert len(entries) == 1
    entry = entries[0]
    assert entry["attachment_id"] == str(c["attachment"].id)
    assert entry["ticket_id"] == str(c["ticket"].id)
    assert entry["message_id"] == str(c["message"].id)
    assert entry["sha256"] == hashlib.sha256(
        c["payload"]
    ).hexdigest()
    assert entry["size_bytes"] == len(c["payload"])

    members = members_of(c)
    assert members[entry["archive_path"]] == c["payload"]


def test_attachment_restore_is_idempotent(
    db_session, attachment_context,
):
    c = attachment_context

    for _ in range(2):
        result = backup.restore_account_backup(
            db_session, c["owner"], c["archive"]
        )
        assert result["support_attachments_restored"] == 1
        assert c["store"].get(
            **c["location"]
        ) == c["payload"]

        row = db_session.get(
            SupportTicketAttachment, c["attachment"].id
        )
        assert row.ticket_id == c["ticket"].id
        assert row.message_id == c["message"].id
        assert row.sha256 == hashlib.sha256(
            c["payload"]
        ).hexdigest()


def test_attachment_metadata_is_recreated(
    db_session, attachment_context,
):
    c = attachment_context
    attachment_id = c["attachment"].id

    db_session.execute(
        delete(SupportTicketAttachment).where(
            SupportTicketAttachment.id == attachment_id
        )
    )
    db_session.flush()
    db_session.expire_all()

    assert db_session.get(
        SupportTicketAttachment, attachment_id
    ) is None

    result = backup.restore_account_backup(
        db_session, c["owner"], c["archive"]
    )

    assert result["support_attachments_restored"] == 1

    recovered = db_session.get(
        SupportTicketAttachment, attachment_id
    )
    assert recovered is not None
    assert recovered.filename == "evidence.txt"
    assert recovered.message_id == c["message"].id
    assert recovered.organization_id == (
        c["owner"].organization_id
    )
    assert c["store"].get(
        **c["location"]
    ) == c["payload"]


@pytest.mark.parametrize(
    "mutation,reason",
    [
        ("invalid_entry", "manifest is invalid"),
        ("wrong_id", "does not match"),
        ("wrong_ticket", "does not match"),
        ("wrong_message", "does not match"),
        ("wrong_hash", "does not match"),
        ("missing_member", "does not match"),
        ("wrong_size", "size or SHA-256"),
        ("corrupted_bytes", "size or SHA-256"),
        ("oversized_bytes", "5 MiB limit"),
    ],
)
def test_invalid_attachment_archive_is_rejected(
    db_session, attachment_context, mutation, reason,
):
    c = attachment_context
    members = members_of(c)
    manifest = json.loads(members["manifest.json"])
    entry = manifest["support_attachment_files"][0]
    path = entry["archive_path"]

    if mutation == "invalid_entry":
        manifest["support_attachment_files"] = ["invalid"]
    elif mutation == "wrong_id":
        entry["attachment_id"] = str(uuid4())
    elif mutation == "wrong_ticket":
        entry["ticket_id"] = str(uuid4())
    elif mutation == "wrong_message":
        entry["message_id"] = str(uuid4())
    elif mutation == "wrong_hash":
        entry["sha256"] = "0" * 64
    elif mutation == "missing_member":
        del members[path]
    elif mutation == "wrong_size":
        entry["size_bytes"] += 1
    elif mutation == "corrupted_bytes":
        data = members[path]
        members[path] = bytes([data[0] ^ 1]) + data[1:]
    elif mutation == "oversized_bytes":
        members[path] = b"x" * (5 * 1024 * 1024 + 1)

    members["manifest.json"] = json.dumps(
        manifest
    ).encode("utf-8")

    with pytest.raises(
        backup.BackupRestoreError, match=reason
    ):
        backup.restore_account_backup(
            db_session,
            c["owner"],
            encode_archive(members),
        )

    assert c["store"].get(
        **c["location"]
    ) == c["payload"]

    row = db_session.get(
        SupportTicketAttachment, c["attachment"].id
    )
    assert row.ticket_id == c["ticket"].id
    assert row.message_id == c["message"].id
    assert row.sha256 == hashlib.sha256(
        c["payload"]
    ).hexdigest()