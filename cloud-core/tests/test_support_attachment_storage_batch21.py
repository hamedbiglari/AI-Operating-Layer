import os
import stat
from pathlib import Path
from uuid import UUID

import pytest

from app.services import support_attachment_storage as storage


ORG = UUID(int=1001)
OTHER_ORG = UUID(int=1002)
OWNER = UUID(int=2001)
OTHER_OWNER = UUID(int=2002)
ATTACHMENT = UUID(int=3001)
OTHER_ATTACHMENT = UUID(int=3002)

PAYLOAD = b"Private attachment evidence"


@pytest.fixture
def private_store(tmp_path):
    root = tmp_path / "storage"
    return storage.SupportAttachmentStore(root), root


def location(
    org=ORG,
    owner=OWNER,
    attachment=ATTACHMENT,
):
    return {
        "organization_id": org,
        "owner_user_id": owner,
        "attachment_id": attachment,
    }


def owner_path(root, org=ORG, owner=OWNER):
    return root / str(org) / f"user_{owner}"


def file_path(
    root,
    org=ORG,
    owner=OWNER,
    attachment=ATTACHMENT,
):
    return owner_path(root, org, owner) / f"{attachment}.bin"


def test_private_file_roundtrip_and_permissions(private_store):
    store, root = private_store

    store.put(**location(), data=PAYLOAD)

    assert store.get(**location()) == PAYLOAD

    path = file_path(root)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    for directory in (
        root,
        root / str(ORG),
        owner_path(root),
    ):
        assert stat.S_IMODE(
            directory.stat().st_mode
        ) == 0o700

    assert not list(root.rglob("*.partial"))


@pytest.mark.parametrize(
    "org,owner",
    [
        (OTHER_ORG, OWNER),
        (ORG, OTHER_OWNER),
        (OTHER_ORG, OTHER_OWNER),
    ],
)
def test_accounts_have_separate_storage(
    private_store, org, owner
):
    store, root = private_store

    store.put(**location(), data=PAYLOAD)

    foreign = location(org=org, owner=owner)

    with pytest.raises(FileNotFoundError):
        store.get(**foreign)

    assert store.delete(**foreign) is False

    store.put(**foreign, data=b"Different account")

    assert store.get(**foreign) == b"Different account"
    assert store.get(**location()) == PAYLOAD


def test_delete_missing_attachment(private_store):
    store, root = private_store

    assert store.delete(**location()) is False


def test_delete_missing_owner(private_store):
    store, root = private_store

    assert store.delete_owner(ORG, OWNER) is False


def test_delete_only_requested_attachment(private_store):
    store, root = private_store

    other = location(attachment=OTHER_ATTACHMENT)

    store.put(**location(), data=PAYLOAD)
    store.put(**other, data=b"Keep this")

    assert store.delete(**location()) is True
    assert store.delete(**location()) is False
    assert store.get(**other) == b"Keep this"


def test_delete_only_requested_owner(private_store):
    store, root = private_store

    other = location(owner=OTHER_OWNER)

    store.put(**location(), data=PAYLOAD)
    store.put(**other, data=b"Keep other owner")

    assert store.delete_owner(ORG, OWNER) is True
    assert store.delete_owner(ORG, OWNER) is False
    assert store.get(**other) == b"Keep other owner"


@pytest.mark.parametrize("operation", ["put", "get", "delete"])
@pytest.mark.parametrize("level", ["tenant", "owner"])
def test_symlink_directories_are_rejected(
    private_store, tmp_path, operation, level
):
    store, root = private_store

    outside = tmp_path / "outside"
    outside.mkdir()

    marker = outside / "sentinel.txt"
    marker.write_bytes(b"Do not modify")

    root.mkdir()

    if level == "tenant":
        (root / str(ORG)).symlink_to(
            outside, target_is_directory=True
        )
    else:
        tenant = root / str(ORG)
        tenant.mkdir()

        owner_path(root).symlink_to(
            outside, target_is_directory=True
        )

    with pytest.raises(PermissionError):
        if operation == "put":
            store.put(**location(), data=PAYLOAD)
        elif operation == "get":
            store.get(**location())
        else:
            store.delete(**location())

    assert marker.read_bytes() == b"Do not modify"
    assert list(outside.iterdir()) == [marker]


@pytest.mark.parametrize("operation", ["get", "delete"])
@pytest.mark.parametrize("destination", ["outside", "other_owner"])
def test_file_symlink_cannot_escape_owner(
    private_store, tmp_path, operation, destination
):
    store, root = private_store

    store.put(**location(), data=PAYLOAD)

    if destination == "outside":
        target = tmp_path / f"{ATTACHMENT}.bin"
        target.write_bytes(b"Protected data")
    else:
        other = location(owner=OTHER_OWNER)

        store.put(**other, data=b"Protected data")

        target = file_path(root, owner=OTHER_OWNER)

    path = file_path(root)
    path.unlink()
    path.symlink_to(target)

    with pytest.raises(PermissionError):
        getattr(store, operation)(**location())

    assert target.read_bytes() == b"Protected data"


@pytest.mark.parametrize("operation", ["get", "delete"])
def test_attachment_identifier_mismatch_is_rejected(
    private_store, operation
):
    store, root = private_store

    other = location(attachment=OTHER_ATTACHMENT)

    store.put(**location(), data=PAYLOAD)
    store.put(**other, data=b"Other attachment")

    path = file_path(root)
    target = file_path(
        root, attachment=OTHER_ATTACHMENT
    )

    path.unlink()
    path.symlink_to(target)

    with pytest.raises(PermissionError):
        getattr(store, operation)(**location())

    assert target.read_bytes() == b"Other attachment"


def test_delete_owner_rejects_owner_symlink(
    private_store
):
    store, root = private_store

    other = location(owner=OTHER_OWNER)
    store.put(**other, data=b"Protected account")

    owner_path(root).symlink_to(
        owner_path(root, owner=OTHER_OWNER),
        target_is_directory=True,
    )

    with pytest.raises(PermissionError):
        store.delete_owner(ORG, OWNER)

    assert store.get(**other) == b"Protected account"


def test_delete_owner_rejects_cross_tenant_symlink(
    private_store
):
    store, root = private_store

    other = location(org=OTHER_ORG)

    store.put(**other, data=b"Protected organization")

    (root / str(ORG)).symlink_to(
        root / str(OTHER_ORG),
        target_is_directory=True,
    )

    rejected = False

    try:
        store.delete_owner(ORG, OWNER)
    except PermissionError:
        rejected = True

    assert file_path(root, org=OTHER_ORG).is_file(), (
        "SECURITY DEFECT: deleting one tenant removed "
        "another tenant's private attachment"
    )

    assert store.get(**other) == b"Protected organization"
    assert rejected, "Cross-tenant directory alias was accepted"


def test_failed_atomic_replace_preserves_previous_bytes(
    private_store, monkeypatch
):
    store, root = private_store

    store.put(**location(), data=PAYLOAD)

    original_replace = Path.replace

    def fail_partial_replace(self, target):
        if self.name.endswith(".partial"):
            raise OSError("Simulated atomic replace failure")

        return original_replace(self, target)

    monkeypatch.setattr(
        Path, "replace", fail_partial_replace
    )

    with pytest.raises(
        OSError, match="Simulated atomic replace failure"
    ):
        store.put(**location(), data=b"New content")

    assert store.get(**location()) == PAYLOAD
    assert not list(root.rglob("*.partial"))


def test_store_singleton_initialization(
    tmp_path, monkeypatch
):
    root = tmp_path / "configured-storage"

    monkeypatch.setattr(
        storage.settings,
        "AIOL_SUPPORT_ATTACHMENT_STORE",
        str(root),
    )

    monkeypatch.setattr(storage, "_store", None)

    first = storage.get_support_attachment_store()
    second = storage.get_support_attachment_store()

    assert first is second

    first.put(**location(), data=PAYLOAD)

    assert file_path(root).read_bytes() == PAYLOAD


def test_explicit_store_injection(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(storage, "_store", None)

    store = storage.SupportAttachmentStore(
        tmp_path / "injected"
    )

    storage.set_support_attachment_store(store)

    assert storage.get_support_attachment_store() is store