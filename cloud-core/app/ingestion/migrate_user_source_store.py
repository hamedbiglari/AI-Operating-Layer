"""Safely copy legacy organization-scoped originals into opaque UUID owner directories.

Run from cloud-core with:
    python -m app.ingestion.migrate_user_source_store

The default is a read-only dry run. Add --apply only after reviewing the
summary. The command never deletes legacy files; unowned or ambiguous rows
are reported and left unchanged.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from sqlalchemy import select

from app.db.session import SessionLocal
from app.ingestion.storage import OriginalSourceStore
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.source import Source
from app.models.user import User


def _is_user_path(store: OriginalSourceStore, *, organization_id, owner_user_id, storage_path: str) -> bool:
    """Recognize the candidate's opaque UUID owner layout, not an email directory."""
    candidate = Path(storage_path)
    if candidate.is_symlink():
        return False
    owner_root = (store.root / str(organization_id) / f"user_{owner_user_id}").resolve()
    try:
        relative = candidate.resolve().relative_to(owner_root)
    except ValueError:
        return False
    return len(relative.parts) == 2


def _legacy_bytes(
    store: OriginalSourceStore, *, organization_id, storage_path: str
) -> tuple[bytes | None, str | None]:
    """Read only the historical <org>/<hash-prefix>/<hash>[.ext] layout."""
    resolved = Path(storage_path).resolve()
    tenant_root = (store.root / str(organization_id)).resolve()
    try:
        parts = resolved.relative_to(tenant_root).parts
    except ValueError:
        return None, "outside_organization_directory"

    if len(parts) != 2:
        return None, "unrecognized_legacy_layout"
    prefix, filename = parts
    digest = filename.split(".", 1)[0]
    if (
        len(prefix) != 2
        or any(char not in "0123456789abcdef" for char in prefix)
        or len(digest) != 64
        or any(char not in "0123456789abcdef" for char in digest)
        or digest[:2] != prefix
    ):
        return None, "unrecognized_legacy_layout"
    if not resolved.is_file():
        return None, "legacy_file_missing"
    try:
        return resolved.read_bytes(), None
    except OSError:
        return None, "legacy_file_unreadable"


def migrate(*, apply: bool, root: Path | None = None) -> int:
    store = OriginalSourceStore(root)
    scanned = planned = copied = already_scoped = blocked = 0

    with SessionLocal() as db:
        rows = db.execute(
            select(DocumentConversion, Source, User)
            .join(Document, Document.id == DocumentConversion.document_id)
            .join(Source, Source.id == Document.source_id)
            .outerjoin(
                User,
                (User.id == Source.owner_user_id)
                & (User.organization_id == Source.organization_id),
            )
            .where(
                DocumentConversion.organization_id == Document.organization_id,
                Document.organization_id == Source.organization_id,
                DocumentConversion.storage_path.is_not(None),
            )
            .order_by(DocumentConversion.created_at.asc())
        ).all()

        for conversion, source, owner in rows:
            scanned += 1
            if (
                owner is None
                or source.owner_user_id is None
                or owner.id != source.owner_user_id
                or owner.organization_id != source.organization_id
            ):
                blocked += 1
                print(f"[blocked] conversion={conversion.id} reason=owner_unverified")
                continue

            if _is_user_path(
                store,
                organization_id=source.organization_id,
                owner_user_id=owner.id,
                storage_path=conversion.storage_path,
            ):
                try:
                    data = store.get(
                        organization_id=source.organization_id,
                        owner_user_id=owner.id,
                        storage_path=conversion.storage_path,
                    )
                except (FileNotFoundError, PermissionError, OSError):
                    blocked += 1
                    print(f"[blocked] conversion={conversion.id} reason=account_file_unreadable")
                    continue
                if (
                    hashlib.sha256(data).hexdigest() != conversion.source_hash
                    or len(data) != conversion.source_size_bytes
                ):
                    blocked += 1
                    print(f"[blocked] conversion={conversion.id} reason=account_file_integrity")
                    continue
                already_scoped += 1
                continue

            data, reason = _legacy_bytes(
                store,
                organization_id=source.organization_id,
                storage_path=conversion.storage_path,
            )
            if reason is not None or data is None:
                blocked += 1
                print(f"[blocked] conversion={conversion.id} reason={reason or 'legacy_read_failed'}")
                continue
            if (
                hashlib.sha256(data).hexdigest() != conversion.source_hash
                or len(data) != conversion.source_size_bytes
            ):
                blocked += 1
                print(f"[blocked] conversion={conversion.id} reason=legacy_file_integrity")
                continue

            if not apply:
                planned += 1
                continue

            try:
                stored = store.put(
                    organization_id=source.organization_id,
                    owner_user_id=owner.id,
                    data=data,
                    filename=conversion.original_filename,
                )
                if stored.source_hash != conversion.source_hash:
                    raise ValueError("stored hash changed")
                conversion.storage_path = stored.storage_path
                db.commit()
                copied += 1
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                blocked += 1
                print(
                    f"[blocked] conversion={conversion.id} "
                    f"reason=migration_error_{type(exc).__name__}"
                )

    mode = "apply" if apply else "dry-run"
    work_count_name = "copied" if apply else "would_copy"
    work_count = copied if apply else planned
    print(
        f"[{mode}] scanned={scanned} {work_count_name}={work_count} "
        f"already_scoped={already_scoped} blocked={blocked} "
        "legacy_files_deleted=0"
    )
    return 1 if blocked else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="copy verified files, update conversion paths, and commit per row",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="source store root (defaults to AIOL_SOURCE_STORE or /var/lib/aiol/sources)",
    )
    args = parser.parse_args()
    return migrate(apply=args.apply, root=args.root)


if __name__ == "__main__":
    raise SystemExit(main())
