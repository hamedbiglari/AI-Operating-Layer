"""Deterministic filesystem race regression tests."""

from pathlib import Path
from uuid import UUID

import pytest

from app.services.support_attachment_storage import (
    SupportAttachmentStore,
)

ORG = UUID(int=4101)
OWNER = UUID(int=4102)
ATTACHMENT = UUID(int=4103)

LOCATION = {
    "organization_id": ORG,
    "owner_user_id": OWNER,
    "attachment_id": ATTACHMENT,
}


@pytest.fixture
def environment(tmp_path):
    root = tmp_path / "storage"
    root.mkdir()

    outside = tmp_path / "protected"
    outside.mkdir()

    sentinel = outside / "sentinel.txt"
    sentinel.write_bytes(b"Protected private data")

    return (
        SupportAttachmentStore(root),
        root,
        outside,
        sentinel,
    )


def assert_protected(outside, sentinel):
    assert sentinel.read_bytes() == b"Protected private data"
    assert list(outside.iterdir()) == [sentinel]


def test_owner_path_rejects_tenant_changed_during_resolution(
    environment, monkeypatch
):
    store, root, outside, sentinel = environment
    tenant = root / str(ORG)
    tenant.mkdir()

    original = Path.resolve
    triggered = False

    def resolve(self, *args, **kwargs):
        nonlocal triggered

        if self == tenant and not triggered:
            triggered = True
            tenant.rename(root / "original-tenant")
            tenant.symlink_to(
                outside, target_is_directory=True
            )

        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)

    with pytest.raises(PermissionError):
        store.put(**LOCATION, data=b"Private payload")

    assert triggered
    assert_protected(outside, sentinel)


@pytest.mark.parametrize("level", ["tenant", "owner"])
def test_put_rejects_directory_changed_after_creation(
    environment, monkeypatch, level
):
    store, root, outside, sentinel = environment

    tenant = root / str(ORG)
    owner = tenant / f"user_{OWNER}"

    selected = tenant if level == "tenant" else owner

    original = Path.mkdir
    triggered = False

    def mkdir(self, *args, **kwargs):
        nonlocal triggered

        result = original(self, *args, **kwargs)

        if self == selected and not triggered:
            triggered = True

            selected.rename(
                selected.with_name(
                    selected.name + "-original"
                )
            )

            selected.symlink_to(
                outside, target_is_directory=True
            )

        return result

    monkeypatch.setattr(Path, "mkdir", mkdir)

    with pytest.raises(PermissionError):
        store.put(**LOCATION, data=b"Private payload")

    assert triggered
    assert_protected(outside, sentinel)


def test_delete_owner_rejects_directory_changed_during_resolution(
    environment, monkeypatch
):
    store, root, outside, sentinel = environment

    store.put(**LOCATION, data=b"Original attachment")

    owner = root / str(ORG) / f"user_{OWNER}"
    preserved = owner.with_name(owner.name + "-original")

    original = Path.resolve
    triggered = False

    def resolve(self, *args, **kwargs):
        nonlocal triggered

        if (
            self == owner
            and kwargs.get("strict") is True
            and not triggered
        ):
            triggered = True

            owner.rename(preserved)

            owner.symlink_to(
                outside, target_is_directory=True
            )

        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)

    with pytest.raises(PermissionError):
        store.delete_owner(ORG, OWNER)

    assert triggered
    assert_protected(outside, sentinel)

    assert (
        preserved / f"{ATTACHMENT}.bin"
    ).read_bytes() == b"Original attachment"