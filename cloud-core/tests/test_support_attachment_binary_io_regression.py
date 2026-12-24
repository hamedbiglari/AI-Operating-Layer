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
