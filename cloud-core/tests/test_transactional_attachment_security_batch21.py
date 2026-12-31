
"""Security regressions for transactional attachment publication."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import engine
from app.services.support_attachment_storage import (
    SupportAttachmentStore,
)
from app.services.transaction_journal import (
    get_transaction_journal,
)


@pytest.fixture
def case(tmp_path):
    store = SupportAttachmentStore(
        tmp_path / "attachments"
    )
    location = {
        "organization_id": uuid4(),
        "owner_user_id": uuid4(),
        "attachment_id": uuid4(),
    }
    return store, location


def attachment_path(store, location):
    return store._owner_path(
        location["organization_id"],
        location["owner_user_id"],
        location["attachment_id"],
    )[2]


def test_modified_file_is_not_removed_on_rollback(case):
    store, location = case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        store.restore_transactionally(
            **location,
            data=b"original",
            journal=get_transaction_journal(db),
        )

        path = attachment_path(store, location)
        path.write_bytes(b"modified")

        db.rollback()

    assert path.read_bytes() == b"modified"


def test_registration_failure_compensates_new_file(
    case, monkeypatch
):
    store, location = case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        journal = get_transaction_journal(db)

        def reject_registration(*args, **kwargs):
            raise RuntimeError("Injected registration failure")

        monkeypatch.setattr(
            journal, "register", reject_registration
        )

        with pytest.raises(
            RuntimeError,
            match="Injected registration failure",
        ):
            store.restore_transactionally(
                **location,
                data=b"temporary",
                journal=journal,
            )

        db.rollback()

    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_existing_symlink_does_not_modify_target(
    case, tmp_path
):
    store, location = case
    store.put(**location, data=b"initial")

    path = attachment_path(store, location)

    outside = tmp_path / "protected.bin"
    outside.write_bytes(b"protected")

    path.unlink()
    path.symlink_to(outside)

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        with pytest.raises(PermissionError):
            store.restore_transactionally(
                **location,
                data=b"replacement",
                journal=get_transaction_journal(db),
            )

        db.rollback()

    assert outside.read_bytes() == b"protected"
    assert path.is_symlink()


def test_committed_adopter_survives_creator_rollback(case):
    store, location = case
    payload = b"shared-valid-content"

    with Session(engine) as creator:
        creator.execute(text("SELECT 1"))

        assert store.restore_transactionally(
            **location,
            data=payload,
            journal=get_transaction_journal(creator),
        )

        with Session(engine) as adopter:
            adopter.execute(text("SELECT 1"))

            store.restore_transactionally(
                **location,
                data=payload,
                journal=get_transaction_journal(adopter),
            )

            adopter.commit()

        creator.rollback()

    assert store.get(**location) == payload
