
"""Transactional attachment storage regression tests."""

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
def storage_case(tmp_path):
    store = SupportAttachmentStore(
        tmp_path / "attachments"
    )

    location = {
        "organization_id": uuid4(),
        "owner_user_id": uuid4(),
        "attachment_id": uuid4(),
    }

    return store, location


def test_new_attachment_commit(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        assert store.restore_transactionally(
            **location,
            data=b"new-content",
            journal=get_transaction_journal(db),
        )

        db.commit()

    assert store.get(**location) == b"new-content"


def test_new_attachment_rollback(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        assert store.restore_transactionally(
            **location,
            data=b"temporary",
            journal=get_transaction_journal(db),
        )

        db.rollback()

    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_existing_identical_attachment(storage_case):
    store, location = storage_case
    store.put(**location, data=b"existing")

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        assert not store.restore_transactionally(
            **location,
            data=b"existing",
            journal=get_transaction_journal(db),
        )

        db.rollback()

    assert store.get(**location) == b"existing"


def test_existing_different_attachment(storage_case):
    store, location = storage_case
    store.put(**location, data=b"protected")

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        with pytest.raises(ValueError):
            store.restore_transactionally(
                **location,
                data=b"conflicting",
                journal=get_transaction_journal(db),
            )

        db.rollback()

    assert store.get(**location) == b"protected"


def test_requires_active_transaction(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        with pytest.raises(
            RuntimeError, match="Active transaction required"
        ):
            store.restore_transactionally(
                **location,
                data=b"not-allowed",
                journal=get_transaction_journal(db),
            )

    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_nested_rollback(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        nested = db.begin_nested()

        store.restore_transactionally(
            **location,
            data=b"nested",
            journal=get_transaction_journal(db),
        )

        nested.rollback()
        db.commit()

    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_nested_commit_outer_rollback(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        nested = db.begin_nested()

        store.restore_transactionally(
            **location,
            data=b"nested",
            journal=get_transaction_journal(db),
        )

        nested.commit()
        db.rollback()

    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_session_close_rolls_back_file(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        store.restore_transactionally(
            **location,
            data=b"uncommitted",
            journal=get_transaction_journal(db),
        )

    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_independent_replacement_is_preserved(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))

        store.restore_transactionally(
            **location,
            data=b"initial",
            journal=get_transaction_journal(db),
        )

        store.put(
            **location,
            data=b"independent-replacement",
        )

        db.rollback()

    assert store.get(**location) == (
        b"independent-replacement"
    )


def test_already_removed_file_rollback(storage_case):
    store, location = storage_case

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        journal = get_transaction_journal(db)

        store.restore_transactionally(
            **location,
            data=b"temporary",
            journal=journal,
        )

        _, _, path = store._owner_path(
            location["organization_id"],
            location["owner_user_id"],
            location["attachment_id"],
        )

        path.unlink()
        db.rollback()

        assert not journal.errors

    with pytest.raises(FileNotFoundError):
        store.get(**location)
