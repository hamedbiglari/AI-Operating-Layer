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

@pytest.mark.parametrize("apply", [False, True])
def test_migration_cli_passes_mode_and_root_to_migration(monkeypatch, migration_root, apply):
    import sys

    args = ["migrate_user_source_store", "--root", str(migration_root)]
    if apply:
        args.append("--apply")
    migrate = Mock(return_value=1)
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(batch, "migrate", migrate)

    assert batch.main() == 1
    migrate.assert_called_once_with(apply=apply, root=migration_root)


def test_migration_module_entrypoint_propagates_exit_status(monkeypatch, capsys):
    import runpy
    import sys

    monkeypatch.setattr(sys, "argv", [batch.__file__, "--help"])

    with pytest.raises(SystemExit) as caught:
        runpy.run_path(batch.__file__, run_name="__main__")

    assert caught.value.code == 0
    assert "--apply" in capsys.readouterr().out


def test_migration_reports_legacy_read_failure(
    migration_root, migration_row, migration_session, monkeypatch, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]

    def refuse_read(path):
        assert path == legacy.resolve()
        raise PermissionError("source temporarily unreadable")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refuse_read)

        assert batch.migrate(apply=True, root=migration_root) == 1

    assert conversion.storage_path == str(legacy)
    assert legacy.read_bytes() == data
    migration_session.commit.assert_not_called()
    assert f"conversion={conversion.id} reason=legacy_file_unreadable" in capsys.readouterr().out


def test_migration_rolls_back_when_store_returns_an_unexpected_digest(
    migration_root, migration_row, migration_session, monkeypatch, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]
    store_put = Mock(return_value=SimpleNamespace(source_hash="unexpected digest"))
    monkeypatch.setattr(OriginalSourceStore, "put", store_put)

    assert batch.migrate(apply=True, root=migration_root) == 1

    store_put.assert_called_once_with(
        organization_id=source.organization_id,
        owner_user_id=owner.id,
        data=data,
        filename=conversion.original_filename,
    )
    migration_session.commit.assert_not_called()
    migration_session.rollback.assert_called_once_with()
    assert conversion.storage_path == str(legacy)
    assert legacy.read_bytes() == data
    assert f"conversion={conversion.id} reason=migration_error_ValueError" in capsys.readouterr().out

def test_migration_dry_run_then_applies_and_keeps_legacy_file(
    migration_root, migration_row, migration_session, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]
    owner_root = migration_root / str(source.organization_id) / f"user_{owner.id}"

    assert batch.migrate(apply=False, root=migration_root) == 0
    assert conversion.storage_path == str(legacy)
    assert not owner_root.exists()
    migration_session.commit.assert_not_called()
    assert "would_copy=1 already_scoped=0 blocked=0" in capsys.readouterr().out

    assert batch.migrate(apply=True, root=migration_root) == 0
    copied_path = Path(conversion.storage_path)
    assert copied_path.is_relative_to(owner_root)
    assert copied_path.read_bytes() == legacy.read_bytes() == data
    migration_session.commit.assert_called_once_with()
    assert "copied=1 already_scoped=0 blocked=0 legacy_files_deleted=0" in capsys.readouterr().out


def test_migration_does_not_treat_symbolic_path_as_verified_owner_copy(
    migration_root, migration_row, migration_session, monkeypatch, capsys,
):
    conversion, source, owner, legacy, data = migration_row
    owner_file = migration_root / str(source.organization_id) / f"user_{owner.id}" / "aa" / "document.pdf"
    conversion.storage_path = str(owner_file)
    original_is_symlink = Path.is_symlink

    def is_symlink(path):
        return path == owner_file or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    migration_session.execute.return_value.all.return_value = [(conversion, source, owner)]

    assert batch.migrate(apply=False, root=migration_root) == 1

    assert conversion.storage_path == str(owner_file)
    assert legacy.read_bytes() == data
    migration_session.commit.assert_not_called()
    assert f"conversion={conversion.id} reason=unrecognized_legacy_layout" in capsys.readouterr().out
