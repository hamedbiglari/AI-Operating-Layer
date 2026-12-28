"""Regression coverage for oversized account backup restore uploads."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException, UploadFile

from app.api.v1.support import _restore_backup_upload
from app.models.user import User


_MAX_BACKUP_BYTES = 512 * 1024 * 1024


class _OversizedPayload:
    """Sentinel payload reporting a length above the upload limit without allocating it."""

    def __len__(self) -> int:
        return _MAX_BACKUP_BYTES + 1


class _RecordingUploadStream:
    def __init__(self) -> None:
        self.read_sizes: list[int] = []
        self.closed = False

    def read(self, size: int = -1) -> _OversizedPayload:
        self.read_sizes.append(size)
        return _OversizedPayload()

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("admin", [False, True])
def test_restore_backup_upload_rejects_archive_over_512_mib(
    db_session, register_org, admin,
):
    target_account = register_org()
    actor_account = register_org()
    target = db_session.get(User, uuid.UUID(target_account["user"]["id"]))
    actor = db_session.get(User, uuid.UUID(actor_account["user"]["id"]))
    assert target is not None
    assert actor is not None

    stream = _RecordingUploadStream()
    upload = UploadFile(file=stream, filename="oversized-account-backup.zip")

    with pytest.raises(HTTPException) as exc_info:
        _restore_backup_upload(upload, target, actor, db_session, admin=admin)

    assert exc_info.value.status_code == 413
    assert exc_info.value.detail == "Account backup ZIP must be 512 MiB or smaller."
    assert stream.read_sizes == [_MAX_BACKUP_BYTES + 1]
    assert stream.closed is True
