"""Regression tests for owner-scoped original source reads and legacy migration."""

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest

from app.ingestion.storage import OriginalSourceStore


@pytest.fixture
def storage_context(tmp_path):
    return OriginalSourceStore(tmp_path / "sources"), uuid4(), uuid4()


def test_read_owner_path_returns_bytes_and_path(storage_context):
    store, organization_id, owner_user_id = storage_context
    payload = b"private source bytes"
    stored = store.put(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        data=payload,
        filename="source.txt",
    )

    data, returned_path = store.get_for_owner(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        storage_path=stored.storage_path,
    )

    assert data == payload
    assert returned_path == stored.storage_path
    assert Path(returned_path).is_file()


@pytest.mark.parametrize(
    "outside_kind",
    ["another_owner", "another_tenant", "outside_root", "missing"],
)
def test_rejects_nonexistent_or_out_of_tenant_paths(
    storage_context, tmp_path, outside_kind
):
    store, organization_id, owner_user_id = storage_context
    payload = b"not readable by this identity"
    if outside_kind == "another_owner":
        other = store.put(
            organization_id=organization_id,
            owner_user_id=uuid4(),
            data=payload,
            filename="source.txt",
        )
        path = other.storage_path
    elif outside_kind == "another_tenant":
        other = store.put(
            organization_id=uuid4(),
            owner_user_id=owner_user_id,
            data=payload,
            filename="source.txt",
        )
        path = other.storage_path
    elif outside_kind == "outside_root":
        external = tmp_path / "external.txt"
        external.write_bytes(payload)
        path = str(external)
    else:
        path = str(store.root / str(organization_id) / "absent" / "file")

    with pytest.raises(PermissionError):
        store.get_for_owner(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=path,
        )


def test_rejects_extra_path_component_inside_owner_directory(
    storage_context, tmp_path
):
    store, organization_id, owner_user_id = storage_context
    digest = hashlib.sha256(b"nested").hexdigest()
    nested = (
        store.root
        / str(organization_id)
        / f"user_{owner_user_id}"
        / digest[:2]
        / "extra"
        / digest
    )
    nested.parent.mkdir(parents=True)
    nested.write_bytes(b"nested")

    with pytest.raises(PermissionError, match="owner content path"):
        store.get_for_owner(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=str(nested),
        )


def test_migrates_valid_legacy_content_and_preserves_safe_suffix(storage_context):
    store, organization_id, owner_user_id = storage_context
    payload = b"legacy document"
    digest = hashlib.sha256(payload).hexdigest()
    legacy_path = store.root / str(organization_id) / digest[:2] / f"{digest}.PDF"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(payload)

    data, migrated_path = store.get_for_owner(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        storage_path=str(legacy_path),
    )

    assert data == payload
    assert Path(migrated_path).is_file()
    assert Path(migrated_path).read_bytes() == payload
    assert Path(migrated_path).suffix == ".pdf"
    assert Path(migrated_path).is_relative_to(
        store.root / str(organization_id) / f"user_{owner_user_id}"
    )
    assert legacy_path.is_file()


def test_legacy_unsafe_suffix_is_dropped(storage_context):
    store, organization_id, owner_user_id = storage_context
    payload = b"legacy executable-looking content"
    digest = hashlib.sha256(payload).hexdigest()
    legacy_path = store.root / str(organization_id) / digest[:2] / f"{digest}.exe"
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(payload)

    data, migrated_path = store.get_for_owner(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        storage_path=str(legacy_path),
    )

    assert data == payload
    assert Path(migrated_path).suffix == ""
    assert Path(migrated_path).is_file()


@pytest.mark.parametrize(
    "legacy_layout", ["wrong_prefix", "wrong_hash_prefix", "invalid_digest"]
)
def test_rejects_invalid_legacy_paths(storage_context, legacy_layout):
    store, organization_id, owner_user_id = storage_context
    if legacy_layout == "wrong_prefix":
        digest = hashlib.sha256(b"valid payload").hexdigest()
        parent = "zz"
        filename = digest
    elif legacy_layout == "wrong_hash_prefix":
        digest = hashlib.sha256(b"valid payload").hexdigest()
        parent = digest[:2]
        filename = "ff" + digest[2:]
    else:
        parent = "ab"
        filename = "ab" + "g" * 62
    legacy_path = store.root / str(organization_id) / parent / filename
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"payload")

    with pytest.raises(PermissionError):
        store.get_for_owner(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=str(legacy_path),
        )


def test_rejects_legacy_path_with_case_mismatched_prefix(storage_context):
    store, organization_id, owner_user_id = storage_context
    digest = (
        "ab" + hashlib.sha256(b"payload").hexdigest()[2:]
    ).upper()
    legacy_path = store.root / str(organization_id) / digest[:2] / digest
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b"payload")

    with pytest.raises(PermissionError, match="hash prefix"):
        store.get_for_owner(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=str(legacy_path),
        )


def test_rejects_bytes_that_do_not_match_content_address(storage_context):
    store, organization_id, owner_user_id = storage_context
    expected = b"expected bytes"
    stored = store.put(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        data=expected,
        filename="source.txt",
    )
    Path(stored.storage_path).write_bytes(b"tampered bytes")

    with pytest.raises(ValueError, match="do not match"):
        store.get_for_owner(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=stored.storage_path,
        )


def test_rejects_owner_path_with_only_one_component(storage_context):
    store, organization_id, owner_user_id = storage_context
    owner_root = store.root / str(organization_id) / f"user_{owner_user_id}"
    owner_root.mkdir(parents=True)
    file_path = owner_root / "ab"
    file_path.write_bytes(b"content")

    with pytest.raises(PermissionError, match="owner content path"):
        store.get_for_owner(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=str(file_path),
        )
