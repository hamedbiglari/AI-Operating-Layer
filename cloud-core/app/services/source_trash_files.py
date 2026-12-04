"""Keep physical trash entries private and preserve deduplicated originals."""
import os
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from app.ingestion.storage import get_store
from app.models.document import Document


def relocate(db, source, *, restoring=False):
    store = get_store()
    docs = db.scalars(select(Document).where(Document.organization_id == source.organization_id,
        Document.source_id == source.id, Document.storage_path.is_not(None)).with_for_update()).all()
    trash_paths = set()
    for doc in docs:
        current = Path(doc.storage_path)
        if restoring:
            if current.parent.parent.name != "trash":
                continue  # Trashed before physical retention was enabled.
            canonical = current.parents[2] / current.name[:2] / current.name
        else:
            canonical = current
        if not store.is_user_path(organization_id=source.organization_id, owner_user_id=source.owner_user_id,
                                  storage_path=str(canonical)):
            raise HTTPException(409, "Original requires owner storage migration")
        bucket = canonical.parents[1] / "trash" / str(source.id)
        trash = bucket / canonical.name
        if trash.resolve() != canonical.resolve().parents[1] / "trash" / str(source.id) / canonical.name:
            raise HTTPException(409, "Invalid trash path")
        if restoring and current.resolve() != trash.resolve():
            raise HTTPException(409, "Trash entry does not belong to this source")
        origin, target = (trash, canonical) if restoring else (canonical, trash)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.link(origin, target)
        except FileExistsError:
            if not origin.samefile(target):
                raise HTTPException(409, "Conflicting stored original")
        doc.storage_path = str(target)
        trash_paths.add(trash)
    return trash_paths


def purge_paths(db, source):
    paths = db.scalars(select(Document.storage_path).where(Document.organization_id == source.organization_id,
        Document.source_id == source.id, Document.storage_path.is_not(None))).all()
    result = set()
    for value in paths:
        path = Path(value)
        if path.parent.name != str(source.id) or path.parent.parent.name != "trash":
            continue
        canonical = path.parents[2] / path.name[:2] / path.name
        if path.resolve() == path.absolute() and get_store().is_user_path(organization_id=source.organization_id,
                owner_user_id=source.owner_user_id, storage_path=str(canonical)):
            result.add(path)
    return result
