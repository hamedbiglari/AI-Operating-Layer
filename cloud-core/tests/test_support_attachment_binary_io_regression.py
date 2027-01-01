"""Attachment reads must preserve every byte on Windows and POSIX."""
from uuid import uuid4

import pytest

from app.services.support_attachment_storage import SupportAttachmentStore


@pytest.mark.parametrize("payload", [
    b"before\x1aafter",
    b"first\r\nsecond\r\n",
    bytes(range(256)),
    b"\x00\x1a\r\n\xff" * 4096,
], ids=["ctrl-z", "crlf", "all-byte-values", "binary-block"])
def test_attachment_round_trip_preserves_binary_bytes(tmp_path, payload):
    store = SupportAttachmentStore(tmp_path / "binary-attachments")
    location = {
        "organization_id": uuid4(),
        "owner_user_id": uuid4(),
        "attachment_id": uuid4(),
    }
    store.put(**location, data=payload)
    assert store.get(**location) == payload


def test_transactional_storage_without_locking_fails_before_writing(tmp_path, monkeypatch):
    from app.services import support_attachment_storage as storage

    # Simulate an installation where fcntl is unavailable, as on Windows.
    monkeypatch.setattr(storage, "fcntl", None)
    root = tmp_path / "private"
    store = SupportAttachmentStore(root)
    with pytest.raises(RuntimeError, match="requires supported file locking"):
        store.restore_transactionally(organization_id=uuid4(), owner_user_id=uuid4(), attachment_id=uuid4(),
                                      data=b"confidential", journal=None)
    assert not root.exists()
    root.mkdir()
    staging = root / ".staging"
    staging.mkdir()
    pending = staging / "pending.stage"
    pending.write_bytes(b"existing")
    with pytest.raises(RuntimeError, match="requires supported file locking"):
        store.recover(None)
    assert pending.read_bytes() == b"existing"
