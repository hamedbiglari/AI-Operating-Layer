"""Branch-coverage regressions for transactional original-source publication."""

import hashlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.db.session import engine
from app.ingestion.storage import OriginalSourceStore
from app.models.original_source_publish import OriginalSourcePublishOp
from app.services import transactional_source_storage as source_storage
from app.services.transaction_journal import get_transaction_journal
from app.services.transactional_source_storage import (
    recover_original_source_publications,
    restore_original_source_transactionally,
)


def make_store(tmp_path):
    return OriginalSourceStore(tmp_path / "sources")


def stage_file(tmp_path, data):
    staging = tmp_path / f"stage-{uuid4().hex}.bin"
    staging.write_bytes(data)
    return staging


def inode_of(path):
    entry = path.lstat()
    return (entry.st_dev, entry.st_ino)


def restore_source(db, store, organization_id, owner_user_id, data, filename="a.txt"):
    return restore_original_source_transactionally(
        store,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        data=data,
        filename=filename,
        journal=get_transaction_journal(db),
    )


def delete_marker(op_id):
    with Session(engine) as db:
        db.execute(
            delete(OriginalSourcePublishOp).where(
                OriginalSourcePublishOp.id == op_id
            )
        )
        db.commit()


def test_source_fcntl_fallback(monkeypatch):
    monkeypatch.setitem(sys.modules, "fcntl", None)
    assert source_storage._load_fcntl() is None


def test_source_staging_directory_symlink(tmp_path):
    store = make_store(tmp_path)
    store.root.mkdir(parents=True, exist_ok=True)
    (store.root / ".staging").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PermissionError):
        source_storage._staging_directory(store, create=False)


def test_source_staging_directory_escape(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    staging = store.root.resolve() / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    original = Path.resolve

    def resolve(self, *args, **kwargs):
        if self == staging:
            return tmp_path / "elsewhere"
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(PermissionError):
        source_storage._staging_directory(store, create=False)


def test_source_committed_directory_symlink(tmp_path):
    store = make_store(tmp_path)
    store.root.mkdir(parents=True, exist_ok=True)
    (store.root / ".committed").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PermissionError):
        source_storage._committed_directory(store, uuid4(), uuid4(), create=False)


def test_source_committed_directory_escape(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    organization_id, owner_user_id = uuid4(), uuid4()
    committed = (
        store.root.resolve()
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
        source_storage._committed_directory(
            store, organization_id, owner_user_id, create=False
        )


def test_source_parse_staging_name():
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = "a" * 64
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, ".txt", created=True
    )
    assert source_storage._parse_staging_name(name) == (
        op_id,
        organization_id,
        owner_user_id,
        digest,
        ".txt",
        True,
    )
    none_name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=False
    )
    assert source_storage._parse_staging_name(none_name)[4] == ""
    assert source_storage._parse_staging_name("not-a-stage") is None
    assert source_storage._parse_staging_name("a__b__c__d__e__z.stage") is None
    assert source_storage._parse_staging_name("a__b__c__d__e__c.stage") is None


def test_source_lock_helpers(monkeypatch):
    monkeypatch.setattr(source_storage, "fcntl", None)
    source_storage._lock(0)
    assert source_storage._try_lock(0) is True

    monkeypatch.setattr(
        source_storage,
        "fcntl",
        SimpleNamespace(
            flock=lambda fd, op: (_ for _ in ()).throw(BlockingIOError()),
            LOCK_EX=1,
            LOCK_NB=2,
        ),
    )
    assert source_storage._try_lock(0) is False


def test_source_remove_file_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr(
        Path,
        "unlink",
        lambda self, *a, **k: (_ for _ in ()).throw(FileNotFoundError()),
    )
    source_storage._remove(tmp_path / "missing")


def test_source_read_regular_guards(tmp_path, monkeypatch):
    target = tmp_path / "f.bin"
    target.write_bytes(b"data")
    link = tmp_path / "link.bin"
    link.symlink_to(target)
    with pytest.raises(PermissionError):
        source_storage._read_regular(link)

    real_fstat = os.fstat

    def different(fd):
        result = real_fstat(fd)
        return os.stat_result(
            (
                result.st_mode,
                result.st_ino + 1,
                result.st_dev,
                result.st_nlink,
                result.st_uid,
                result.st_gid,
                result.st_size,
                result.st_atime,
                result.st_mtime,
                result.st_ctime,
            )
        )

    monkeypatch.setattr(os, "fstat", different)
    with pytest.raises(PermissionError):
        source_storage._read_regular(target)


def test_source_existing_digest_conflict(tmp_path):
    target = tmp_path / "f.bin"
    target.write_bytes(b"data")
    with pytest.raises(ValueError):
        source_storage._existing_digest(target, "0" * 64)


def test_source_ensure_committed_ref_existing_and_unsafe(tmp_path):
    store = make_store(tmp_path)
    organization_id, owner_user_id = uuid4(), uuid4()
    digest = hashlib.sha256(b"data").hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"data")
    ref = source_storage._ensure_committed_ref(
        store, organization_id, owner_user_id, digest, ".txt", target
    )
    assert ref.exists()
    assert (
        source_storage._ensure_committed_ref(
            store, organization_id, owner_user_id, digest, ".txt", target
        )
        == ref
    )
    ref.unlink()
    other = tmp_path / "other.bin"
    other.write_bytes(b"x")
    ref.symlink_to(other)
    with pytest.raises(PermissionError):
        source_storage._ensure_committed_ref(
            store, organization_id, owner_user_id, digest, ".txt", target
        )


def test_source_finalize_branches(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    digest = hashlib.sha256(b"data").hexdigest()

    # target missing -> link created
    organization_id, owner_user_id = uuid4(), uuid4()
    staging = stage_file(tmp_path, b"data")
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    source_storage._finalize(
        staging=staging,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        digest=digest,
        suffix=".txt",
        target=target,
        store=store,
        inode=inode_of(staging),
    )
    assert target.read_bytes() == b"data"

    # FileExistsError race
    organization_id, owner_user_id = uuid4(), uuid4()
    staging = stage_file(tmp_path, b"data")
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    real_link = os.link
    state = {"done": False}

    def flaky_link(src, dst, *args, **kwargs):
        if Path(dst) == target and not state["done"]:
            state["done"] = True
            target.parent.mkdir(parents=True, exist_ok=True)
            real_link(src, dst)
            raise FileExistsError()
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "link", flaky_link)
    source_storage._finalize(
        staging=staging,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        digest=digest,
        suffix=".txt",
        target=target,
        store=store,
        inode=inode_of(staging),
    )
    monkeypatch.undo()
    assert target.read_bytes() == b"data"

    # unsafe final path
    organization_id, owner_user_id = uuid4(), uuid4()
    staging = stage_file(tmp_path, b"data")
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(tmp_path / "missing")
    with pytest.raises(PermissionError):
        source_storage._finalize(
            staging=staging,
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            digest=digest,
            suffix=".txt",
            target=target,
            store=store,
            inode=inode_of(staging),
        )

    # inode differs and existing digest is not True
    organization_id, owner_user_id = uuid4(), uuid4()
    staging = stage_file(tmp_path, b"data")
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"different")
    monkeypatch.setattr(source_storage, "_existing_digest", lambda path, d: None)
    with pytest.raises(ValueError):
        source_storage._finalize(
            staging=staging,
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            digest=digest,
            suffix=".txt",
            target=target,
            store=store,
            inode=inode_of(staging),
        )
    monkeypatch.undo()

    # inode differs but existing digest matches -> finalize succeeds
    organization_id, owner_user_id = uuid4(), uuid4()
    staging = stage_file(tmp_path, b"data")
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"data")
    source_storage._finalize(
        staging=staging,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        digest=digest,
        suffix=".txt",
        target=target,
        store=store,
        inode=inode_of(staging),
    )
    assert target.read_bytes() == b"data"


def test_source_rollback_branches(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    data = b"data"
    digest = hashlib.sha256(data).hexdigest()

    def rollback(staging, target_path, inode, organization_id, owner_user_id):
        source_storage._rollback(
            staging=staging,
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            digest=digest,
            suffix=".txt",
            target=target_path,
            store=store,
            inode=inode,
        )

    def fresh_target():
        organization_id, owner_user_id = uuid4(), uuid4()
        target = store._path_for(
            organization_id, owner_user_id, digest, ".txt"
        )
        return organization_id, owner_user_id, target

    # committed ref exists -> preserved
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    source_storage._ensure_committed_ref(
        store, organization_id, owner_user_id, digest, ".txt", target
    )
    rollback(
        stage_file(tmp_path, data),
        target,
        inode_of(target),
        organization_id,
        owner_user_id,
    )
    assert target.exists()

    # _committed_ref raises PermissionError
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    monkeypatch.setattr(
        source_storage,
        "_committed_ref",
        lambda *a, **k: (_ for _ in ()).throw(PermissionError()),
    )
    rollback(
        stage_file(tmp_path, data),
        target,
        inode_of(target),
        organization_id,
        owner_user_id,
    )
    monkeypatch.undo()

    # target missing
    organization_id, owner_user_id, target = fresh_target()
    rollback(
        stage_file(tmp_path, data),
        target,
        (0, 0),
        organization_id,
        owner_user_id,
    )

    # symlink target
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(tmp_path / "missing")
    rollback(
        stage_file(tmp_path, data),
        target,
        (0, 0),
        organization_id,
        owner_user_id,
    )

    # inode mismatch
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    rollback(
        stage_file(tmp_path, data),
        target,
        (0, 0),
        organization_id,
        owner_user_id,
    )

    # nlink > 1
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    extra = tmp_path / f"extra-{uuid4().hex}.bin"
    os.link(target, extra)
    rollback(
        stage_file(tmp_path, data),
        target,
        inode_of(target),
        organization_id,
        owner_user_id,
    )

    # _read_regular raises
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    monkeypatch.setattr(
        source_storage,
        "_read_regular",
        lambda p: (_ for _ in ()).throw(PermissionError()),
    )
    rollback(
        stage_file(tmp_path, data),
        target,
        inode_of(target),
        organization_id,
        owner_user_id,
    )
    monkeypatch.undo()

    # digest mismatch
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"different")
    rollback(
        stage_file(tmp_path, data),
        target,
        inode_of(target),
        organization_id,
        owner_user_id,
    )

    # unlink raises FileNotFoundError
    organization_id, owner_user_id, target = fresh_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    real_unlink = Path.unlink

    def flaky_unlink(self, *args, **kwargs):
        if self == target:
            raise FileNotFoundError()
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    rollback(
        stage_file(tmp_path, data),
        target,
        inode_of(target),
        organization_id,
        owner_user_id,
    )
    monkeypatch.undo()

def test_source_delete_op_connection_and_error():
    with engine.connect() as connection:
        session = Session(bind=connection)
        source_storage._delete_op(session, uuid4())
        session.close()

    class Boom:
        def execute(self, *args, **kwargs):
            raise RuntimeError("boom")

    class FakeSession:
        def get_bind(self):
            return Boom()

    source_storage._delete_op(FakeSession(), uuid4())


def test_source_restore_requires_active_transaction(tmp_path):
    store = make_store(tmp_path)
    with Session(engine) as db:
        journal = get_transaction_journal(db)
        with pytest.raises(RuntimeError):
            restore_original_source_transactionally(
                store,
                organization_id=uuid4(),
                owner_user_id=uuid4(),
                data=b"x",
                filename="a.txt",
                journal=journal,
            )


def test_source_restore_link_race_same_bytes(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    organization_id, owner_user_id = uuid4(), uuid4()
    data = b"same-bytes"
    digest = hashlib.sha256(data).hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    real_link = os.link
    state = {"done": False}

    def flaky_link(src, dst, *args, **kwargs):
        if Path(dst) == target and not state["done"]:
            state["done"] = True
            target.parent.mkdir(parents=True, exist_ok=True)
            real_link(src, dst)
            raise FileExistsError()
        return real_link(src, dst, *args, **kwargs)

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        monkeypatch.setattr(os, "link", flaky_link)
        stored = restore_source(
            db, store, organization_id, owner_user_id, data
        )
        db.commit()
    assert stored.deduplicated is True
    assert Path(stored.storage_path).read_bytes() == data


def test_source_restore_link_race_different_bytes(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    organization_id, owner_user_id = uuid4(), uuid4()
    data = b"race"
    digest = hashlib.sha256(data).hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    real_link = os.link
    state = {"done": False}

    def flaky_link(src, dst, *args, **kwargs):
        if Path(dst) == target and not state["done"]:
            state["done"] = True
            raise FileExistsError()
        return real_link(src, dst, *args, **kwargs)

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        monkeypatch.setattr(os, "link", flaky_link)
        with pytest.raises(FileExistsError):
            restore_source(db, store, organization_id, owner_user_id, data)
        db.rollback()


def test_source_restore_flush_failure_compensates(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    organization_id, owner_user_id = uuid4(), uuid4()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        monkeypatch.setattr(
            db, "flush", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("flush"))
        )
        with pytest.raises(RuntimeError):
            restore_source(db, store, organization_id, owner_user_id, b"data")
        db.rollback()
    digest = hashlib.sha256(b"data").hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, ".txt")
    assert not target.exists()


def test_source_restore_open_lock_failure(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        monkeypatch.setattr(
            source_storage,
            "_open_lock_file",
            lambda *a, **k: (_ for _ in ()).throw(OSError("no lock")),
        )
        with pytest.raises(OSError):
            restore_source(
                db, store, uuid4(), uuid4(), b"data"
            )
        db.rollback()


def test_source_recover_without_staging(tmp_path):
    store = make_store(tmp_path)
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts == {"published": 0, "adopted": 0, "removed": 0, "conflicts": 0}


def test_source_recover_invalid_names(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    (staging / "garbage.stage").write_bytes(b"x")
    (staging / "other.txt").write_bytes(b"x")
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 0


def test_source_recover_lock_open_failure(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = hashlib.sha256(b"x").hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    stage = staging / name
    stage.write_bytes(b"x")
    source_storage._lock_path(stage).symlink_to(tmp_path / "missing")
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 0


def test_source_recover_skips_locked(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = hashlib.sha256(b"x").hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    (staging / name).write_bytes(b"x")
    monkeypatch.setattr(source_storage, "_try_lock", lambda fd: False)
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 0


def test_source_recover_staging_vanishes(tmp_path, monkeypatch):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = hashlib.sha256(b"x").hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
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
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 0


def test_source_recover_non_regular(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = hashlib.sha256(b"x").hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    target_dir = tmp_path / "adir"
    target_dir.mkdir()
    (staging / name).symlink_to(target_dir, target_is_directory=True)
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 0


def test_source_recover_removes_orphan_created(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    data = b"orphan"
    digest = hashlib.sha256(data).hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    stage = staging / name
    stage.write_bytes(data)
    target = store._path_for(organization_id, owner_user_id, digest, "")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.link(stage, target)
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 1
    assert not target.exists()


def test_source_recover_removes_orphan_adopted(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    data = b"adopted"
    digest = hashlib.sha256(data).hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=False
    )
    stage = staging / name
    target = store._path_for(organization_id, owner_user_id, digest, "")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    os.link(target, stage)
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] == 1
    assert target.exists()


def test_source_recover_digest_mismatch(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    data = b"payload"
    digest = hashlib.sha256(data).hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    stage = staging / name
    stage.write_bytes(data)
    target = store._path_for(organization_id, owner_user_id, digest, "")
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash="0" * 64,
                suffix="",
                storage_path=str(target),
                byte_size=len(data),
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["conflicts"] == 1
    delete_marker(op_id)
    stage.unlink(missing_ok=True)


def test_source_recover_finalize_conflict(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    data = b"payload"
    digest = hashlib.sha256(data).hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    stage = staging / name
    stage.write_bytes(data)
    target = store._path_for(organization_id, owner_user_id, digest, "")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"different")
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix="",
                storage_path=str(target),
                byte_size=len(data),
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["conflicts"] == 1
    delete_marker(op_id)
    stage.unlink(missing_ok=True)


def test_source_recover_publishes(tmp_path):
    store = make_store(tmp_path)
    staging = source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    data = b"publish-me"
    digest = hashlib.sha256(data).hexdigest()
    name = source_storage._staging_name(
        op_id, organization_id, owner_user_id, digest, "", created=True
    )
    stage = staging / name
    stage.write_bytes(data)
    target = store._path_for(organization_id, owner_user_id, digest, "")
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix="",
                storage_path=str(target),
                byte_size=len(data),
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        counts = recover_original_source_publications(store, db)
    assert counts["published"] == 1
    assert target.read_bytes() == data


def test_source_recover_keeps_marker_target_missing(tmp_path):
    store = make_store(tmp_path)
    source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = hashlib.sha256(b"x").hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, "")
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix="",
                storage_path=str(target),
                byte_size=1,
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        recover_original_source_publications(store, db)
    with Session(engine) as db:
        assert db.get(OriginalSourcePublishOp, op_id) is not None
    delete_marker(op_id)


def test_source_recover_keeps_marker_without_ref(tmp_path):
    store = make_store(tmp_path)
    source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    data = b"data"
    digest = hashlib.sha256(data).hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, "")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix="",
                storage_path=str(target),
                byte_size=len(data),
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        recover_original_source_publications(store, db)
    with Session(engine) as db:
        assert db.get(OriginalSourcePublishOp, op_id) is not None
    delete_marker(op_id)


def test_source_recover_skips_marker_unsafe_target(tmp_path):
    store = make_store(tmp_path)
    source_storage._staging_directory(store, create=True)
    op_id, organization_id, owner_user_id = uuid4(), uuid4(), uuid4()
    digest = hashlib.sha256(b"x").hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, "")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(tmp_path / "missing")
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix="",
                storage_path=str(target),
                byte_size=1,
                state="pending",
            )
        )
        db.commit()
    with Session(engine) as db:
        recover_original_source_publications(store, db)
    with Session(engine) as db:
        assert db.get(OriginalSourcePublishOp, op_id) is not None
    target.unlink(missing_ok=True)
    delete_marker(op_id)


def test_source_recover_deletes_orphan_marker(tmp_path):
    store = make_store(tmp_path)
    organization_id, owner_user_id = uuid4(), uuid4()
    data = b"committed"
    digest = hashlib.sha256(data).hexdigest()
    target = store._path_for(organization_id, owner_user_id, digest, "")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    source_storage._ensure_committed_ref(
        store, organization_id, owner_user_id, digest, "", target
    )
    op_id = uuid4()
    with Session(engine) as db:
        db.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix="",
                storage_path=str(target),
                byte_size=len(data),
                state="pending",
            )
        )
        db.commit()
    source_storage._staging_directory(store, create=True)
    with Session(engine) as db:
        recover_original_source_publications(store, db)
    with Session(engine) as db:
        assert db.get(OriginalSourcePublishOp, op_id) is None
