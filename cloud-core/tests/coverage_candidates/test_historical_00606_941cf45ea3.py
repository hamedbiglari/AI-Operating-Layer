"""Regression coverage for persist_source_only owner verification."""

import uuid

import pytest

from app.ingestion.storage import OriginalSourceStore, set_store
from app.services.ingestion_service import persist_source_only


@pytest.fixture(autouse=True)
def temp_store(tmp_path):
    set_store(OriginalSourceStore(root=tmp_path / "sources"))
    yield
    set_store(OriginalSourceStore())


def test_persist_source_only_refuses_source_without_verified_owner(db_session, tmp_path):
    organization_id = uuid.uuid4()
    source_id = uuid.uuid4()
    payload = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

    with pytest.raises(PermissionError, match="Source has no verified owner"):
        persist_source_only(
            db_session,
            organization_id=organization_id,
            actor_user_id=None,
            source_id=source_id,
            filename="unowned.pdf",
            data=payload,
            commit=False,
        )

    stored_files = [path for path in (tmp_path / "sources").rglob("*") if path.is_file()]
    assert stored_files == []
