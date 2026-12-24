"""Regression tests for account restore filesystem consistency."""

import json
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import delete

from app.api.v1 import support
from app.models.support_ticket import SupportTicketAttachment
from app.services import account_backup_service as backup

from tests.test_account_backup_attachments_batch21 import (
    attachment_context,
    members_of,
    encode_archive,
)


def restore_upload(db, owner, payload):
    return support._restore_backup_upload(
        UploadFile(
            file=BytesIO(payload),
            filename="account-backup.zip",
        ),
        owner,
        owner,
        db,
        admin=False,
    )


def invalid_second_attachment(context):
    members = members_of(context)
    manifest = json.loads(members["manifest.json"])
    original = manifest["support_attachment_files"][0]

    invalid = dict(original)
    invalid["attachment_id"] = str(uuid4())

    manifest["support_attachment_files"].append(invalid)
    members["manifest.json"] = json.dumps(manifest).encode()

    return encode_archive(members)


def test_failed_second_attachment_leaves_no_new_file(
    db_session, attachment_context,
):
    c = attachment_context
    assert c["store"].delete(**c["location"])

    with pytest.raises(FileNotFoundError):
        c["store"].get(**c["location"])

    with pytest.raises(
        backup.BackupRestoreError,
        match="does not match",
    ):
        backup.restore_account_backup(
            db_session,
            c["owner"],
            invalid_second_attachment(c),
        )

    with pytest.raises(FileNotFoundError):
        c["store"].get(**c["location"])


def test_failed_restore_preserves_existing_valid_file(
    db_session, attachment_context,
):
    c = attachment_context

    with pytest.raises(
        backup.BackupRestoreError,
        match="does not match",
    ):
        backup.restore_account_backup(
            db_session,
            c["owner"],
            invalid_second_attachment(c),
        )

    assert c["store"].get(**c["location"]) == c["payload"]


def test_audit_failure_rolls_back_restored_metadata_and_file(
    db_session, attachment_context, monkeypatch,
):
    c = attachment_context
    owner = c["owner"]
    attachment_id = c["location"]["attachment_id"]

    db_session.execute(
        delete(SupportTicketAttachment).where(
            SupportTicketAttachment.id == attachment_id
        )
    )
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(
        SupportTicketAttachment, attachment_id
    ) is None

    assert c["store"].delete(**c["location"])

    calls = []

    def fail_audit(*args, **kwargs):
        calls.append(True)
        raise RuntimeError("Injected audit persistence failure")

    monkeypatch.setattr(
        support, "record_audit_log", fail_audit
    )

    with pytest.raises(HTTPException) as exc:
        restore_upload(db_session, owner, c["archive"])

    assert exc.value.status_code == 422
    assert calls == [True]

    db_session.expire_all()

    assert db_session.get(
        SupportTicketAttachment, attachment_id
    ) is None, "Database rollback did not remove restored metadata"

    with pytest.raises(FileNotFoundError):
        c["store"].get(**c["location"])


def test_restore_retry_after_invalid_archive(
    db_session, attachment_context,
):
    c = attachment_context

    assert c["store"].delete(**c["location"])

    with pytest.raises(backup.BackupRestoreError):
        backup.restore_account_backup(
            db_session,
            c["owner"],
            invalid_second_attachment(c),
        )

    for _ in range(2):
        result = backup.restore_account_backup(
            db_session, c["owner"], c["archive"]
        )

        assert result["support_attachments_restored"] == 1
        assert c["store"].get(
            **c["location"]
        ) == c["payload"]

        row = db_session.get(
            SupportTicketAttachment,
            c["location"]["attachment_id"],
        )

        assert row is not None
        assert row.ticket_id == c["ticket"].id
        assert row.message_id == c["message"].id

def test_restore_skips_attachment_whose_ticket_is_not_accepted(
    db_session, attachment_context,
):
    c = attachment_context
    members = members_of(c)
    manifest = json.loads(members["manifest.json"])
    original = manifest["support_attachment_files"][0]
    orphan_ticket = str(uuid4())

    record_name = "records/support_ticket_attachments.jsonl"
    records = [
        json.loads(line)
        for line in members[record_name].decode("utf-8").splitlines()
        if line.strip()
    ]
    for record in records:
        if record["id"] == original["attachment_id"]:
            record["ticket_id"] = orphan_ticket
    members[record_name] = "\n".join(
        json.dumps(record) for record in records
    ).encode("utf-8")
    manifest["support_attachment_files"][0]["ticket_id"] = orphan_ticket
    members["manifest.json"] = json.dumps(manifest).encode()

    assert c["store"].delete(**c["location"])

    result = backup.restore_account_backup(
        db_session, c["owner"], encode_archive(members)
    )
    assert result["support_attachments_restored"] == 0
    with pytest.raises(FileNotFoundError):
        c["store"].get(**c["location"])


def test_restore_conflicting_file_raises_backup_error(
    db_session, attachment_context, monkeypatch,
):
    c = attachment_context
    assert c["store"].delete(**c["location"])
    target = c["store"]._owner_path(
        c["location"]["organization_id"],
        c["location"]["owner_user_id"],
        c["location"]["attachment_id"],
    )[2]

    def fake_get(**kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"conflicting-bytes")
        raise FileNotFoundError()

    monkeypatch.setattr(c["store"], "get", fake_get)
    with pytest.raises(backup.BackupRestoreError, match="different bytes"):
        backup.restore_account_backup(
            db_session, c["owner"], c["archive"]
        )