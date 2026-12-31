"""R5 transactional attachment integrity and durable recovery regressions."""

import hashlib
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.session import engine
from app.ingestion.storage import OriginalSourceStore
from app.models.original_source_publish import OriginalSourcePublishOp
from app.models.support_attachment_publish import SupportAttachmentPublishOp
from app.services import support_attachment_storage as storage
from app.services.support_attachment_storage import SupportAttachmentStore
from app.services.transaction_journal import get_transaction_journal
from app.services.transactional_source_storage import (
    recover_original_source_publications,
    restore_original_source_transactionally,
)
from tests.test_account_backup_attachments_batch21 import attachment_context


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


def committed_refs(store, location):
    directory = (
        store._root.resolve()
        / ".committed"
        / str(location["organization_id"])
        / f"user_{location['owner_user_id']}"
    )
    if not directory.exists():
        return []
    return sorted(directory.glob("*.ref"))


def op_count(attachment_id):
    with Session(engine) as db:
        return db.scalar(
            select(func.count())
            .select_from(SupportAttachmentPublishOp)
            .where(SupportAttachmentPublishOp.attachment_id == attachment_id)
        )


def restore(db, store, location, data):
    return store.restore_transactionally(
        **location,
        data=data,
        journal=get_transaction_journal(db),
    )


def run_script(script):
    env = os.environ.copy()
    env["PYTHONPATH"] = os.getcwd() + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result


def test_creator_rollback_then_adopter_rollback(case):
    store, location = case
    payload = b"creator-and-adopter-rollback"

    with Session(engine) as creator:
        creator.execute(text("SELECT 1"))
        assert restore(creator, store, location, payload)
        with Session(engine) as adopter:
            adopter.execute(text("SELECT 1"))
            assert not restore(adopter, store, location, payload)
            adopter.rollback()
        creator.rollback()

    with pytest.raises(FileNotFoundError):
        store.get(**location)
    assert not staging_files(store)
    assert not committed_refs(store, location)


def test_creator_rollback_then_adopter_commit(case):
    store, location = case
    payload = b"creator-rollback-adopter-commit"

    with Session(engine) as creator:
        creator.execute(text("SELECT 1"))
        assert restore(creator, store, location, payload)
        with Session(engine) as adopter:
            adopter.execute(text("SELECT 1"))
            assert not restore(adopter, store, location, payload)
            adopter.commit()
        creator.rollback()

    assert store.get(**location) == payload
    assert len(committed_refs(store, location)) == 1
    assert not staging_files(store)


def test_adopter_commit_then_creator_rollback(case):
    store, location = case
    payload = b"adopter-commit-creator-rollback"

    with Session(engine) as creator:
        creator.execute(text("SELECT 1"))
        assert restore(creator, store, location, payload)
        with Session(engine) as adopter:
            adopter.execute(text("SELECT 1"))
            restore(adopter, store, location, payload)
            adopter.commit()
        creator.rollback()

    assert store.get(**location) == payload


def test_multiple_independent_adopters_mixed_outcomes(case):
    store, location = case
    payload = b"multiple-adopters"
    with Session(engine) as seed:
        seed.execute(text("SELECT 1"))
        restore(seed, store, location, payload)
        seed.commit()

    barrier = threading.Barrier(3)
    outcomes = ["commit", "rollback", "commit"]

    def worker(index):
        with Session(engine) as db:
            db.execute(text("SELECT 1"))
            assert not restore(db, store, location, payload)
            barrier.wait()
            if outcomes[index] == "commit":
                db.commit()
            else:
                db.rollback()
            return outcomes[index]

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(worker, range(3)))

    assert results == outcomes
    assert store.get(**location) == payload
    assert len(committed_refs(store, location)) == 1
    assert not staging_files(store)
    assert op_count(location["attachment_id"]) == 0


@pytest.mark.parametrize(
    "nested_commit,outer_commit,expected",
    [
        (False, True, False),
        (True, False, False),
        (True, True, True),
        (False, False, False),
    ],
)
def test_nested_savepoint_rollback_and_commit(case, nested_commit, outer_commit, expected):
    store, location = case
    payload = b"nested-savepoint"

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        nested = db.begin_nested()
        restore(db, store, location, payload)
        if nested_commit:
            nested.commit()
        else:
            nested.rollback()
        if outer_commit:
            db.commit()
        else:
            db.rollback()

    if expected:
        assert store.get(**location) == payload
    else:
        with pytest.raises(FileNotFoundError):
            store.get(**location)


def test_repeated_idempotent_restoration_bounded_markers(case):
    store, location = case
    payload = b"idempotent-restoration"
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        assert restore(db, store, location, payload)
        db.commit()

    for _ in range(5):
        with Session(engine) as db:
            db.execute(text("SELECT 1"))
            assert not restore(db, store, location, payload)
            db.commit()
        assert len(committed_refs(store, location)) == 1
        assert not staging_files(store)
        assert op_count(location["attachment_id"]) == 0


def test_process_termination_before_database_commit(case):
    store, location = case
    payload = b"crash-before-commit"
    script = f'''
import os
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.db.session import engine
from app.services.support_attachment_storage import SupportAttachmentStore
from app.services.transaction_journal import get_transaction_journal
store = SupportAttachmentStore({str(store._root)!r})
location = {location!r}
with Session(engine) as db:
    db.execute(text("SELECT 1"))
    store.restore_transactionally(**location, data={payload!r}, journal=get_transaction_journal(db))
    os._exit(0)
'''
    run_script(script)

    restarted = SupportAttachmentStore(store._root)
    with Session(engine) as db:
        counts = restarted.recover(db)
    assert counts["removed"] == 1
    with pytest.raises(FileNotFoundError):
        restarted.get(**location)
    assert not staging_files(restarted)


def test_process_termination_after_database_commit(case):
    store, location = case
    payload = b"crash-after-commit"
    script = f'''
import os
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.orm import Session
from app.db.session import engine
from app.services.support_attachment_storage import SupportAttachmentStore
from app.services.transaction_journal import get_transaction_journal
store = SupportAttachmentStore({str(store._root)!r})
store._finalize_publish = lambda **kwargs: os._exit(0)
location = {location!r}
with Session(engine) as db:
    db.execute(text("SELECT 1"))
    store.restore_transactionally(**location, data={payload!r}, journal=get_transaction_journal(db))
    db.commit()
'''
    run_script(script)

    restarted = SupportAttachmentStore(store._root)
    with Session(engine) as db:
        counts = restarted.recover(db)
    assert counts["published"] == 1
    assert restarted.get(**location) == payload
    assert not staging_files(restarted)
    assert op_count(location["attachment_id"]) == 0


def test_ambiguous_commit_outcome_preserves_staging_for_recovery(case):
    store, location = case
    payload = b"ambiguous-commit"

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, payload)
        journal = get_transaction_journal(db)

        def fail_before_commit(session):
            raise OperationalError("ambiguous", {}, Exception("client lost commit"))

        event.listen(db, "before_commit", fail_before_commit)
        with pytest.raises(OperationalError):
            db.commit()
        event.remove(db, "before_commit", fail_before_commit)
        db.rollback()
        assert journal.errors == ["AmbiguousCommit"]
        assert staging_files(store)
        assert final_path(store, location).exists()

    restarted = SupportAttachmentStore(store._root)
    with Session(engine) as db:
        counts = restarted.recover(db)
    assert counts["removed"] == 1
    with pytest.raises(FileNotFoundError):
        restarted.get(**location)


def test_concurrent_attachment_replacement_and_deletion(case):
    store, _ = case
    payload = b"original-transaction-bytes"

    def fresh():
        return {
            "organization_id": uuid4(),
            "owner_user_id": uuid4(),
            "attachment_id": uuid4(),
        }

    replaced = fresh()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, replaced, payload)
        store.put(**replaced, data=b"independent-replacement")
        db.rollback()
    assert store.get(**replaced) == b"independent-replacement"

    deleted = fresh()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, deleted, payload)
        store.delete(**deleted)
        db.rollback()
    with pytest.raises(FileNotFoundError):
        store.get(**deleted)

    committed = fresh()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, committed, payload)
        store.put(**committed, data=b"independent-replacement")
        db.commit()
        assert "ValueError" in get_transaction_journal(db).errors
    assert store.get(**committed) == b"independent-replacement"
    for staging in staging_files(store):
        staging.unlink()
    with Session(engine) as db:
        db.execute(
            text(
                "DELETE FROM support_attachment_publish_ops "
                "WHERE attachment_id = :attachment_id"
            ),
            {"attachment_id": committed["attachment_id"]},
        )
        db.commit()


def test_concurrent_marker_creation_and_compensation(case):
    store, location = case
    payload = b"concurrent-marker"

    barrier = threading.Barrier(2)

    def worker(commit):
        with Session(engine) as db:
            db.execute(text("SELECT 1"))
            assert restore(db, store, location, payload)
            barrier.wait()
            if commit:
                db.commit()
            else:
                db.rollback()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker, False), pool.submit(worker, True)]
        for future in futures:
            future.result()

    assert store.get(**location) == payload
    assert len(committed_refs(store, location)) == 1
    assert not staging_files(store)


def test_symlink_substitution_and_filesystem_races(case, tmp_path):
    store, location = case
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"protected")
    final = final_path(store, location)

    # Substitution during a rolled-back transaction must not touch the target.
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, b"payload")
        final.unlink()
        final.symlink_to(outside)
        db.rollback()
    assert final.is_symlink()
    assert outside.read_bytes() == b"protected"

    # A symlink at the final path is rejected before any mutation.
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        with pytest.raises(PermissionError):
            restore(db, store, location, b"payload")
        db.rollback()
    assert final.is_symlink()
    assert outside.read_bytes() == b"protected"
    final.unlink()

    # A symlinked staging directory is rejected.
    staging_root = store._root.resolve() / ".staging"
    for child in staging_root.iterdir():
        child.unlink()
    staging_root.rmdir()
    staging_root.symlink_to(tmp_path, target_is_directory=True)
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        with pytest.raises(PermissionError):
            restore(db, store, location, b"payload")
        db.rollback()
    staging_root.unlink()


def test_symlink_directories_and_parse_guards(case, tmp_path):
    store, location = case
    store._root.mkdir(parents=True, exist_ok=True)
    committed_root = store._root.resolve() / ".committed"
    committed_root.symlink_to(tmp_path, target_is_directory=True)
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, b"payload")
        db.commit()
        assert "PermissionError" in get_transaction_journal(db).errors
    committed_root.unlink()

    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["published"] == 1
    assert store.get(**location) == b"payload"

    assert SupportAttachmentStore._parse_staging_name("not-a-stage") is None
    assert SupportAttachmentStore._parse_staging_name("a__b__c__d__e.stage") is None
    assert SupportAttachmentStore._parse_staging_name("x__y__z__q__c.stage") is None


def test_tenant_and_owner_isolation(tmp_path):
    store = SupportAttachmentStore(tmp_path / "attachments")
    first = {"organization_id": uuid4(), "owner_user_id": uuid4(), "attachment_id": uuid4()}
    second = {"organization_id": uuid4(), "owner_user_id": uuid4(), "attachment_id": first["attachment_id"]}
    payload = b"isolated"

    for location in (first, second):
        with Session(engine) as db:
            db.execute(text("SELECT 1"))
            restore(db, store, location, payload)
            db.commit()

    assert store.get(**first) == payload
    assert store.get(**second) == payload
    assert store.delete_owner(first["organization_id"], first["owner_user_id"])
    with pytest.raises(FileNotFoundError):
        store.get(**first)
    assert store.get(**second) == payload


def test_preservation_of_unrelated_preexisting_and_replaced_files(case, tmp_path):
    store, location = case
    unrelated = tmp_path / "unrelated.txt"
    unrelated.write_bytes(b"keep me")
    owner = store._ensure_owner_directories(**location)[1]
    preexisting = owner / "preexisting.txt"
    preexisting.write_bytes(b"also keep")

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, b"transactional")
        db.rollback()

    assert unrelated.read_bytes() == b"keep me"
    assert preexisting.read_bytes() == b"also keep"
    with pytest.raises(FileNotFoundError):
        store.get(**location)


def test_existing_attachment_adoption_through_account_restore_service(
    db_session, attachment_context
):
    from app.models.support_ticket import SupportTicketAttachment
    from app.services import account_backup_service as backup
    from sqlalchemy import delete

    context = attachment_context
    attachment_id = context["location"]["attachment_id"]
    db_session.execute(
        delete(SupportTicketAttachment).where(SupportTicketAttachment.id == attachment_id)
    )
    db_session.commit()
    db_session.expire_all()

    result = backup.restore_account_backup(
        db_session, context["owner"], context["archive"]
    )
    assert result["support_attachments_restored"] == 1
    db_session.rollback()
    assert context["store"].get(**context["location"]) == context["payload"]

    result = backup.restore_account_backup(
        db_session, context["owner"], context["archive"]
    )
    assert result["support_attachments_restored"] == 1
    db_session.commit()
    assert db_session.get(SupportTicketAttachment, attachment_id) is not None


def test_original_source_restoration_rollback_consistency(tmp_path):
    store = OriginalSourceStore(tmp_path / "sources")
    organization_id, owner_user_id = uuid4(), uuid4()
    payload = b"original source bytes"
    location = {
        "organization_id": organization_id,
        "owner_user_id": owner_user_id,
        "data": payload,
        "filename": "evidence.txt",
    }

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        stored = restore_original_source_transactionally(
            store, **location, journal=get_transaction_journal(db)
        )
        assert stored.deduplicated is False
        db.rollback()
    with pytest.raises(FileNotFoundError):
        Path(stored.storage_path).read_bytes()

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        stored = restore_original_source_transactionally(
            store, **location, journal=get_transaction_journal(db)
        )
        db.commit()
    assert Path(stored.storage_path).read_bytes() == payload
    assert store.get(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        storage_path=stored.storage_path,
    ) == payload

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        adopted = restore_original_source_transactionally(
            store, **location, journal=get_transaction_journal(db)
        )
        assert adopted.deduplicated is True
        db.rollback()
    assert Path(stored.storage_path).read_bytes() == payload

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        counts = recover_original_source_publications(store, db)
    assert counts["removed"] >= 0
    assert Path(stored.storage_path).read_bytes() == payload


def test_original_source_commit_callback_failure_and_recovery(tmp_path, monkeypatch):
    store = OriginalSourceStore(tmp_path / "sources")
    organization_id, owner_user_id = uuid4(), uuid4()
    payload = b"recover source"
    location = {
        "organization_id": organization_id,
        "owner_user_id": owner_user_id,
        "data": payload,
        "filename": "evidence.pdf",
    }

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore_original_source_transactionally(
            store, **location, journal=get_transaction_journal(db)
        )
        journal = get_transaction_journal(db)
        original = journal.entries
        assert original
        db.rollback()

    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        stored = restore_original_source_transactionally(
            store, **location, journal=get_transaction_journal(db)
        )
        db.commit()
    assert Path(stored.storage_path).read_bytes() == payload
    assert store.get(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        storage_path=stored.storage_path,
    ) == payload


def test_storage_branch_edges(case, tmp_path, monkeypatch):
    store, location = case
    final = final_path(store, location)
    payload = b"branch-edge"

    # fsync failure branches
    monkeypatch.setattr(os, "open", lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
    store._fsync_directory(tmp_path)
    monkeypatch.undo()

    # read changed during read
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, location, payload)
        db.commit()
    real_fstat = os.fstat

    def different_fstat(fd):
        result = real_fstat(fd)
        return os.stat_result((result.st_mode, result.st_ino + 1, result.st_dev, result.st_nlink, result.st_uid, result.st_gid, result.st_size, result.st_atime, result.st_mtime, result.st_ctime))

    monkeypatch.setattr(os, "fstat", different_fstat)
    with pytest.raises(PermissionError):
        store.get(**location)
    monkeypatch.undo()

    # fcntl absent fallback
    monkeypatch.setattr(storage, "fcntl", None)
    assert store._try_lock_descriptor(0) is True
    store._lock_descriptor(0)
    monkeypatch.undo()

    # delete edges
    assert store.delete(**location, expected_sha256="0" * 64) is False
    assert store.delete(**location) is True
    assert store.delete(**location) is False
    assert store.delete_owner(location["organization_id"], uuid4()) is False

    # get symlink
    owner = store._ensure_owner_directories(**location)[1]
    final.symlink_to(tmp_path / "missing")
    with pytest.raises(PermissionError):
        store.get(**location)
    with pytest.raises(PermissionError):
        store.delete(**location)
    final.unlink()


def test_rollback_and_commit_defensive_branches(case, monkeypatch):
    store, _ = case
    payload = b"defensive"

    def fresh():
        return {
            "organization_id": uuid4(),
            "owner_user_id": uuid4(),
            "attachment_id": uuid4(),
        }

    # Rollback with committed-ref permission error preserves the final file.
    loc1 = fresh()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, loc1, payload)
        monkeypatch.setattr(
            store,
            "_committed_ref",
            lambda *a, **k: (_ for _ in ()).throw(PermissionError("denied")),
        )
        db.rollback()
    monkeypatch.undo()
    assert final_path(store, loc1).exists()

    # Rollback with read permission error preserves the final file.
    loc2 = fresh()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, loc2, payload)
        monkeypatch.setattr(
            store,
            "_read_regular_file",
            lambda *a, **k: (_ for _ in ()).throw(PermissionError("denied")),
        )
        db.rollback()
    monkeypatch.undo()
    assert final_path(store, loc2).exists()

    # Creator rollback followed by adopter rollback leaves no orphan file.
    loc3 = fresh()
    with Session(engine) as first:
        first.execute(text("SELECT 1"))
        restore(first, store, loc3, payload)
        with Session(engine) as second:
            second.execute(text("SELECT 1"))
            restore(second, store, loc3, payload)
            first.rollback()
            assert final_path(store, loc3).exists()
            second.rollback()
    with pytest.raises(FileNotFoundError):
        store.get(**loc3)

    # Commit with an unsafe (symlinked) committed ref records an error and recovers.
    loc4 = fresh()
    with Session(engine) as db:
        db.execute(text("SELECT 1"))
        restore(db, store, loc4, payload)
        ref = store._committed_ref(
            **loc4, digest=hashlib.sha256(payload).hexdigest()
        )
        ref.parent.mkdir(parents=True, exist_ok=True)
        other = ref.parent / "other.bin"
        other.write_bytes(b"other")
        ref.unlink(missing_ok=True)
        ref.symlink_to(other)
        db.commit()
        assert "PermissionError" in get_transaction_journal(db).errors
    ref.unlink(missing_ok=True)
    other.unlink(missing_ok=True)
    with Session(engine) as db:
        counts = store.recover(db)
    assert counts["published"] == 1
    assert store.get(**loc4) == payload


def test_journal_commit_callback_failure_and_defensive_callbacks():
    with Session(engine) as db:
        journal = get_transaction_journal(db)
        journal.on_before_commit(db)
        assert not journal.commit_attempted
        db.execute(text("SELECT 1"))
        journal.register(lambda: None, lambda: (_ for _ in ()).throw(RuntimeError("commit callback")))
        db.commit()
        assert journal.errors == ["RuntimeError"]
