"""Regression tests for original source storage integrity."""

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest

from app.ingestion.storage import OriginalSourceStore


@pytest.fixture
def storage_context(tmp_path):
    return OriginalSourceStore(tmp_path), uuid4(), uuid4()


def put(store, org, owner, payload):
    return store.put(
        organization_id=org,
        owner_user_id=owner,
        data=payload,
        filename="evidence.txt",
    )


def read(store, org, owner, stored):
    return store.get(
        organization_id=org,
        owner_user_id=owner,
        storage_path=stored.storage_path,
    )


def test_healthy_file_is_deduplicated(storage_context):
    store, org, owner = storage_context
    payload = b"original evidence"

    first = put(store, org, owner, payload)
    second = put(store, org, owner, payload)

    assert not first.deduplicated
    assert second.deduplicated
    assert first.storage_path == second.storage_path
    assert read(store, org, owner, second) == payload


@pytest.mark.parametrize("same_size", [True, False])
def test_corrupted_file_is_repaired(
    storage_context, same_size
):
    store, org, owner = storage_context
    payload = b"original evidence"

    first = put(store, org, owner, payload)
    path = Path(first.storage_path)

    if same_size:
        damaged = bytes([payload[0] ^ 1]) + payload[1:]
        assert len(damaged) == len(payload)
    else:
        damaged = payload[:-1]

    assert damaged != payload
    path.write_bytes(damaged)

    with pytest.raises(ValueError):
        read(store, org, owner, first)

    repaired = put(store, org, owner, payload)

    assert not repaired.deduplicated
    assert repaired.storage_path == first.storage_path
    assert repaired.byte_size == len(payload)
    assert repaired.source_hash == hashlib.sha256(
        payload
    ).hexdigest()

    assert path.read_bytes() == payload
    assert read(store, org, owner, repaired) == payload

    assert not list(path.parent.glob("*.partial"))

    repeated = put(store, org, owner, payload)
    assert repeated.deduplicated


def test_repair_does_not_affect_another_owner(
    storage_context
):
    store, org, owner = storage_context
    other = uuid4()
    payload = b"shared content"

    first = put(store, org, owner, payload)
    second = put(store, org, other, payload)

    assert first.storage_path != second.storage_path

    Path(first.storage_path).write_bytes(
        b"x" * len(payload)
    )

    repaired = put(store, org, owner, payload)

    assert read(store, org, owner, repaired) == payload
    assert read(store, org, other, second) == payload

    with pytest.raises(PermissionError):
        read(store, org, other, repaired)


def test_repair_does_not_affect_another_tenant(
    storage_context
):
    store, org, owner = storage_context
    other_org = uuid4()
    payload = b"shared tenant content"

    first = put(store, org, owner, payload)
    second = put(store, other_org, owner, payload)

    assert first.storage_path != second.storage_path

    Path(first.storage_path).write_bytes(
        b"x" * len(payload)
    )

    repaired = put(store, org, owner, payload)

    assert read(store, org, owner, repaired) == payload
    assert read(store, other_org, owner, second) == payload

    with pytest.raises(PermissionError):
        read(store, other_org, owner, repaired)