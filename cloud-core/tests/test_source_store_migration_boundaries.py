import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.ingestion import migrate_user_source_store as batch
from app.ingestion.storage import OriginalSourceStore


@pytest.fixture
def migration_root():
    with TemporaryDirectory(prefix="aiol-") as directory:
        yield Path(directory)


@pytest.fixture
def migration_row(migration_root):
    data = b"verified original"
    digest = hashlib.sha256(data).hexdigest()
    organization_id = uuid4()
    owner = SimpleNamespace(id=uuid4(), organization_id=organization_id)
    source = SimpleNamespace(owner_user_id=owner.id, organization_id=organization_id)
    legacy = migration_root / str(organization_id) / digest[:2] / f"{digest}.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(data)
    conversion = SimpleNamespace(
        id=uuid4(), storage_path=str(legacy), source_hash=digest,
        source_size_bytes=len(data), original_filename="source.pdf",
    )
    return conversion, source, owner, legacy, data


@pytest.fixture
def migration_session(monkeypatch):
    from contextlib import nullcontext

    session = Mock()
    monkeypatch.setattr(batch, "SessionLocal", lambda: nullcontext(session))
    return session


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("unknown_owner", "owner_unverified"),
        ("foreign_owner", "owner_unverified"),
        ("outside_organization", "outside_organization_directory"),
        ("unsupported_layout", "unrecognized_legacy_layout"),
        ("missing_file", "legacy_file_missing"),
        ("legacy_integrity", "legacy_file_integrity"),
        ("owner_file_missing", "account_file_unreadable"),
        ("owner_file_integrity", "account_file_integrity"),
    ],
)
def test_migration_preserves_blocked_rows(
    case, reason, migration_root, migration_row, migration_session, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    if case == "unknown_owner":
        owner = None
    elif case == "foreign_owner":
        owner.organization_id = uuid4()
    elif case == "outside_organization":
        conversion.storage_path = str(migration_root / "other-tenant.pdf")
    elif case == "unsupported_layout":
        conversion.storage_path = str(legacy.parent / "unhashed.pdf")
    elif case == "missing_file":
        conversion.storage_path = str(legacy.with_suffix(".txt"))
    elif case == "legacy_integrity":
        conversion.source_size_bytes += 1
    else:
        store = OriginalSourceStore(migration_root)
        stored = store.put(
            organization_id=source.organization_id, owner_user_id=owner.id,
            data=data, filename="source.pdf",
        )
        conversion.storage_path = stored.storage_path
        if case == "owner_file_missing":
            Path(stored.storage_path).unlink()
        else:
            conversion.source_size_bytes += 1

    previous_path = conversion.storage_path
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]

    assert batch.migrate(apply=True, root=migration_root) == 1

    assert conversion.storage_path == previous_path
    assert legacy.read_bytes() == data
    migration_session.commit.assert_not_called()
    migration_session.rollback.assert_not_called()
    output = capsys.readouterr().out
    assert f"conversion={conversion.id} reason={reason}" in output
    assert "copied=0 already_scoped=0 blocked=1 legacy_files_deleted=0" in output


def test_migration_rolls_back_failed_commit(
    migration_root, migration_row, migration_session, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]
    migration_session.commit.side_effect = RuntimeError("write failed")

    assert batch.migrate(apply=True, root=migration_root) == 1

    migration_session.commit.assert_called_once_with()
    migration_session.rollback.assert_called_once_with()
    assert legacy.read_bytes() == data
    output = capsys.readouterr().out
    assert f"conversion={conversion.id} reason=migration_error_RuntimeError" in output
    assert "copied=0 already_scoped=0 blocked=1 legacy_files_deleted=0" in output


def test_migration_recognizes_verified_owner_copy(
    migration_root, migration_row, migration_session, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    stored = OriginalSourceStore(migration_root).put(
        organization_id=source.organization_id, owner_user_id=owner.id,
        data=data, filename="source.pdf",
    )
    conversion.storage_path = stored.storage_path
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]

    assert batch.migrate(apply=True, root=migration_root) == 0

    assert conversion.storage_path == stored.storage_path
    assert legacy.read_bytes() == data
    migration_session.commit.assert_not_called()
    assert "copied=0 already_scoped=1 blocked=0 legacy_files_deleted=0" in capsys.readouterr().out
