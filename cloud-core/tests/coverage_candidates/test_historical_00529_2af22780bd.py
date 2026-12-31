from pathlib import Path
from uuid import uuid4

import app.ingestion.storage as storage


def test_get_store_initializes_and_then_returns_singleton(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "_store", None)
    monkeypatch.setattr(storage, "OriginalSourceStore", lambda: object())

    first = storage.get_store()
    second = storage.get_store()

    assert first is second
    assert first is not None


def test_delete_tenant_removes_tenant_tree_and_ignores_missing_directory(tmp_path):
    store = storage.OriginalSourceStore(root=tmp_path)
    tenant_id = uuid4()
    tenant_root = tmp_path / str(tenant_id)
    tenant_root.mkdir()
    (tenant_root / "nested").mkdir()
    (tenant_root / "nested" / "source.txt").write_bytes(b"source")

    store.delete_tenant(tenant_id)

    assert not tenant_root.exists()
    # rmtree(ignore_errors=True) makes deleting an absent tenant idempotent.
    store.delete_tenant(tenant_id)
    assert not tenant_root.exists()
