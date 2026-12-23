"""Branch-coverage regressions for transactional attachment publication."""

import hashlib
import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.session import engine
from app.models.support_attachment_publish import SupportAttachmentPublishOp
from app.services import support_attachment_storage as storage
from app.services.support_attachment_storage import SupportAttachmentStore
from app.services.transaction_journal import get_transaction_journal


@pytest.fixture
def case(tmp_path):
    store = SupportAttachmentStore(tmp_path / "attachments")
    location = {
        "organization_id": uuid4(),
        "owner_user_id": uuid4(),
        "attachment_id": uuid4(),
    }
    return store, location


def final_path(store, location):
    return store._owner_path(
        location["organization_id"],
        location["owner_user_id"],
        location["attachment_id"],
    )[2]


def staging_files(store):
    directory = store._root.resolve() / ".staging"
    if not directory.exists():
        return []
    return sorted(directory.glob("*.stage"))


def restore(db, store, location, data):
    return store.restore_transactionally(
        **location, data=data, journal=get_transaction_journal(db)
    )


def cleanup_attachment(store, attachment_id):
    for staging in staging_files(store):
        staging.unlink(missing_ok=True)
    with Session(engine) as db:
        db.execute(
            delete(SupportAttachmentPublishOp).where(
                SupportAttachmentPublishOp.attachment_id == attachment_id
            )
        )
        db.commit()


def test_fcntl_load_fallback(monkeypatch):
    monkeypatch.setitem(sys.modules, "fcntl", None)
    assert storage._load_fcntl() is None


def test_staging_directory_escape_rejected(case, tmp_path, monkeypatch):
    store, _ = case
    staging = store._root.resolve() / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    original = Path.resolve

    def resolve(self, *args, **kwargs):
        if self == staging:
            return tmp_path / "elsewhere"
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(PermissionError):
        store._staging_directory(create=False)


def test_committed_directory_escape_rejected(case, tmp_path, monkeypatch):
    store, _ = case
    organization_id, owner_user_id = uuid4(), uuid4()
    committed = (
        store._root.resolve()
        / ".committed"
        / str(organization_id)
        / f"user_{owner_user_id}"
    )
    committed.mkdir(parents=True, exist_ok=True)
    original = Path.resolve

    def resolve(self, *args, **kwargs):
        if self == committed:
            return tmp_path / "elsewhere"
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(PermissionError):
        store._committed_directory(organization_id, owner_user_id, create=False)


def test_fsync_directory_fsync_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("no fsync"))
    )
    SupportAttachmentStore._fsync_directory(tmp_path)


def test_try_lock_blocking(monkeypatch):
    monkeypatch.setattr(
        storage.fcntl,
        "flock",
        lambda fd, op: (_ for _ in ()).throw(BlockingIOError()),
    )
    assert SupportAttachmentStore._try_lock_descriptor(0) is False


def test_finalize_publish_recreates_missing_final(case):
    store, location = case
    payload = b"recreate-final"
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        assert restore(db, store, location, payload)
        final_path(store, location).unlink()
        db.commit()
    assert store.get(**location) == payload


def test_finalize_publish_link_race(case, monkeypatch):
    store, location = case
    payload = b"link-race"
    final = final_path(store, location)
    real_link = os.link
    state = {"done": False}

    def flaky_link(src, dst, *args, **kwargs):
        if Path(dst) == final and not state["done"]:
            state["done"] = True
            real_link(src, dst)
            raise FileExistsError()
        return real_link(src, dst, *args, **kwargs)

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, payload)
        final.unlink()
        monkeypatch.setattr(os, "link", flaky_link)
        db.commit()
    assert store.get(**location) == payload


def test_finalize_publish_rejects_symlink_final(case, tmp_path):
    store, location = case
    payload = b"symlink-final"
    final = final_path(store, location)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"protected")
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, payload)
        final.unlink()
        final.symlink_to(outside)
        db.commit()
        assert "PermissionError" in get_transaction_journal(db).errors
    assert outside.read_bytes() == b"protected"
    final.unlink(missing_ok=True)
    cleanup_attachment(store, location["attachment_id"])


def test_finalize_publish_same_digest_different_inode(case):
    store, location = case
    payload = b"same-digest-new-inode"
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, payload)
        store.put(**location, data=payload)
        db.commit()
    assert store.get(**location) == payload


def test_delete_publish_op_connection_and_error(case):
    store, _ = case
    with engine.connect() as connection:
        session = Session(bind=connection)
        store._delete_publish_op(session, uuid4())
        session.close()

    class Boom:
        def execute(self, *args, **kwargs):
            raise RuntimeError("boom")

    class FakeSession:
        def get_bind(self):
            return Boom()

    store._delete_publish_op(FakeSession(), uuid4())


def test_remove_committed_refs_edges(case, tmp_path, monkeypatch):
    store, location = case
    organization_id = location["organization_id"]
    owner_user_id = location["owner_user_id"]
    attachment_id = location["attachment_id"]

    store._root.mkdir(parents=True, exist_ok=True)
    committed_base = store._root.resolve() / ".committed"
    committed_base.symlink_to(tmp_path, target_is_directory=True)
    store._remove_committed_refs(organization_id, owner_user_id, attachment_id)
    committed_base.unlink()

    directory = store._committed_directory(
        organization_id, owner_user_id, create=True
    )
    symlink_ref = directory / f"{attachment_id}.{'a' * 64}.ref"
    target = tmp_path / "target.bin"
    target.write_bytes(b"x")
    symlink_ref.symlink_to(target)
    store._remove_committed_refs(organization_id, owner_user_id, attachment_id)
    assert symlink_ref.is_symlink()

    real_ref = directory / f"{attachment_id}.{'b' * 64}.ref"
    real_ref.write_bytes(b"y")
    real_unlink = Path.unlink

    def flaky_unlink(self, *args, **kwargs):
        if self == real_ref:
            raise OSError("nope")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    store._remove_committed_refs(organization_id, owner_user_id, attachment_id)
    monkeypatch.undo()
    assert real_ref.exists()


def test_restore_link_race_different_bytes(case, monkeypatch):
    store, location = case
    payload = b"race-payload"
    final = final_path(store, location)
    real_link = os.link
    state = {"done": False}

    def flaky_link(src, dst, *args, **kwargs):
        if Path(dst) == final and not state["done"]:
            state["done"] = True
            raise FileExistsError()
        return real_link(src, dst, *args, **kwargs)

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        monkeypatch.setattr(os, "link", flaky_link)
        with pytest.raises(FileExistsError):
            restore(db, store, location, payload)
        db.rollback()


def test_restore_open_lock_failure(case, monkeypatch):
    store, location = case
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        monkeypatch.setattr(
            store,
            "_open_lock_file",
            lambda *a, **k: (_ for _ in ()).throw(OSError("no lock")),
        )
        with pytest.raises(OSError):
            restore(db, store, location, b"payload")
        db.rollback()


def test_recover_without_staging_directory(case):
    store, _ = case
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts == {"published": 0, "adopted": 0, "removed": 0, "conflicts": 0}


def test_recover_skips_invalid_staging_names(case):
    store, _ = case
    staging = store._staging_directory(create=True)
    (staging / "garbage.stage").write_bytes(b"x")
    (staging / "notstage.txt").write_bytes(b"x")
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["removed"] == 0
    assert counts["conflicts"] == 0


def test_recover_lock_open_failure(case, tmp_path):
    store, _ = case
    staging = store._staging_directory(create=True)
    op_id = uuid4()
    name = store._staging_name(
        op_id, uuid4(), uuid4(), uuid4(), created=True
    )
    stage = staging / name
    stage.write_bytes(b"x")
    store._lock_path(stage).symlink_to(tmp_path / "missing")
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["removed"] == 0


def test_recover_skips_locked_staging(case, monkeypatch):
    store, _ = case
    staging = store._staging_directory(create=True)
    op_id = uuid4()
    name = store._staging_name(
        op_id, uuid4(), uuid4(), uuid4(), created=True
    )
    (staging / name).write_bytes(b"x")
    monkeypatch.setattr(store, "_try_lock_descriptor", lambda fd: False)
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["removed"] == 0


def test_recover_staging_vanishes(case, monkeypatch):
    store, _ = case
    staging = store._staging_directory(create=True)
    op_id = uuid4()
    name = store._staging_name(
        op_id, uuid4(), uuid4(), uuid4(), created=True
    )
    stage = staging / name
    stage.write_bytes(b"x")
    real_open = os.open

    def flaky_open(path, *args, **kwargs):
        if Path(path) == stage:
            raise FileNotFoundError()
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", flaky_open)
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["removed"] == 0


def test_recover_skips_non_regular_staging(case, tmp_path):
    store, _ = case
    staging = store._staging_directory(create=True)
    op_id = uuid4()
    name = store._staging_name(
        op_id, uuid4(), uuid4(), uuid4(), created=True
    )
    target_dir = tmp_path / "adir"
    target_dir.mkdir()
    (staging / name).symlink_to(target_dir, target_is_directory=True)
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["removed"] == 0


def test_recover_detects_digest_mismatch(case):
    store, _ = case
    staging = store._staging_directory(create=True)
    op_id = uuid4()
    organization_id, owner_user_id, attachment_id = uuid4(), uuid4(), uuid4()
    name = store._staging_name(
        op_id, organization_id, owner_user_id, attachment_id, created=True
    )
    stage = staging / name
    stage.write_bytes(b"payload")
    with Session(engine) as db:
        db.add(
            SupportAttachmentPublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                attachment_id=attachment_id,
                sha256="0" * 64,
                byte_size=7,
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["conflicts"] == 1
    cleanup_attachment(store, attachment_id)


def test_recover_finalize_conflict(case):
    store, location = case
    payload = b"finalize-conflict"
    staging = store._staging_directory(create=True)
    op_id = uuid4()
    name = store._staging_name(
        op_id,
        location["organization_id"],
        location["owner_user_id"],
        location["attachment_id"],
        created=True,
    )
    (staging / name).write_bytes(payload)
    _, _, final = store._ensure_owner_directories(**location)
    final.write_bytes(b"different-bytes")
    digest = hashlib.sha256(payload).hexdigest()
    with Session(engine) as db:
        db.add(
            SupportAttachmentPublishOp(
                id=op_id,
                organization_id=location["organization_id"],
                owner_user_id=location["owner_user_id"],
                attachment_id=location["attachment_id"],
                sha256=digest,
                byte_size=len(payload),
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["conflicts"] == 1
    cleanup_attachment(store, location["attachment_id"])


def test_recover_cleans_orphan_marker_row(case):
    store, location = case
    payload = b"orphan-marker"
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, payload)
        db.commit()
    digest = hashlib.sha256(payload).hexdigest()
    row_id = uuid4()
    with Session(engine) as db:
        db.add(
            SupportAttachmentPublishOp(
                id=row_id,
                organization_id=location["organization_id"],
                owner_user_id=location["owner_user_id"],
                attachment_id=location["attachment_id"],
                sha256=digest,
                byte_size=len(payload),
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        store.recover(db)
    with Session(engine) as db:
        assert db.get(SupportAttachmentPublishOp, row_id) is None


def test_recover_keeps_marker_when_final_missing(case):
    store, location = case
    row_id = uuid4()
    with Session(engine) as db:
        db.add(
            SupportAttachmentPublishOp(
                id=row_id,
                organization_id=location["organization_id"],
                owner_user_id=location["owner_user_id"],
                attachment_id=location["attachment_id"],
                sha256=hashlib.sha256(b"x").hexdigest(),
                byte_size=1,
                state="pending",
            )
        )
        db.commit()
    store._staging_directory(create=True)
    with Session(engine) as db:
        store.recover(db)
    with Session(engine) as db:
        assert db.get(SupportAttachmentPublishOp, row_id) is not None
    cleanup_attachment(store, location["attachment_id"])


def test_recover_keeps_marker_without_committed_ref(case):
    store, location = case
    payload = b"no-committed-ref"
    digest = hashlib.sha256(payload).hexdigest()
    _, _, final = store._ensure_owner_directories(**location)
    final.write_bytes(payload)
    row_id = uuid4()
    with Session(engine) as db:
        db.add(
            SupportAttachmentPublishOp(
                id=row_id,
                organization_id=location["organization_id"],
                owner_user_id=location["owner_user_id"],
                attachment_id=location["attachment_id"],
                sha256=digest,
                byte_size=len(payload),
                state="pending",
            )
        )
        db.commit()
    store._staging_directory(create=True)
    with Session(engine) as db:
        store.recover(db)
    with Session(engine) as db:
        assert db.get(SupportAttachmentPublishOp, row_id) is not None
    cleanup_attachment(store, location["attachment_id"])


def test_recover_skips_marker_with_unsafe_final(case, tmp_path):
    store, location = case
    _, _, final = store._ensure_owner_directories(**location)
    final.symlink_to(tmp_path / "missing")
    row_id = uuid4()
    with Session(engine) as db:
        db.add(
            SupportAttachmentPublishOp(
                id=row_id,
                organization_id=location["organization_id"],
                owner_user_id=location["owner_user_id"],
                attachment_id=location["attachment_id"],
                sha256=hashlib.sha256(b"x").hexdigest(),
                byte_size=1,
                state="pending",
            )
        )
        db.commit()
    store._staging_directory(create=True)
    with Session(engine) as db:
        store.recover(db)
    with Session(engine) as db:
        assert db.get(SupportAttachmentPublishOp, row_id) is not None
    final.unlink(missing_ok=True)
    cleanup_attachment(store, location["attachment_id"])


def test_delete_owner_committed_permission_error(case, tmp_path):
    store, location = case
    store.put(**location, data=b"payload")
    committed_base = store._root.resolve() / ".committed"
    shutil.rmtree(committed_base)
    committed_base.symlink_to(tmp_path, target_is_directory=True)
    assert store.delete_owner(
        location["organization_id"], location["owner_user_id"]
    ) is True


def test_delete_with_matching_expected_hash(case):
    store, location = case
    store.put(**location, data=b"payload")
    digest = hashlib.sha256(b"payload").hexdigest()
    assert store.delete(**location, expected_sha256=digest) is True
    assert not final_path(store, location).exists()


def test_journal_ambiguous_without_release_and_failing_release():
    with Session(engine) as db:
        journal = get_transaction_journal(db)
        db.execute(text("SELECT 1"))
        journal.register(lambda: None)

        def fail(session):
            raise OperationalError("ambiguous", {}, Exception("lost"))

        event.listen(db, "before_commit", fail)
        with pytest.raises(OperationalError):
            db.commit()
        event.remove(db, "before_commit", fail)
        db.rollback()
        assert journal.errors == ["AmbiguousCommit"]

    with Session(engine) as db:
        journal = get_transaction_journal(db)
        db.execute(text("SELECT 1"))
        journal.register(
            lambda: None,
            None,
            lambda: (_ for _ in ()).throw(RuntimeError("release")),
        )

        def fail(session):
            raise OperationalError("ambiguous", {}, Exception("lost"))

        event.listen(db, "before_commit", fail)
        with pytest.raises(OperationalError):
            db.commit()
        event.remove(db, "before_commit", fail)
        db.rollback()
        assert "AmbiguousCommit" in journal.errors
        assert "RuntimeError" in journal.errors