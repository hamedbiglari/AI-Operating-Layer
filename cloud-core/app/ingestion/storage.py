"""
Original source retention (P12-01, ADR-070).

THE DEFECT THIS FIXES

Ingestion discarded the uploaded bytes after conversion and wrote
`storage_path=None`. That breaks the architecture's own rule — the original
is authoritative and Markdown is derived — and it is irreversible: once a
converter upgrade makes better Markdown possible, there is nothing left to
reconvert.

    Original Source -> Conversion -> Canonical Markdown -> Derived
    NOT
    Original Source -> Markdown -> original discarded

STORAGE LAYOUT

    <root>/<organization_id>/user_<owner UUID>/<sha256[:2]>/<sha256>[.ext]

Content-addressed within one user's private directory. Identical bytes owned
by different users are stored separately. The path is scoped by tenant and opaque user UUID. The uploaded filename is
NEVER part of the path; it is recorded as data. Historical tenant-level paths
are validated and moved into the owner's directory on first read.

This is a filesystem backend behind a narrow interface. An object-store
implementation slots in without touching callers; what matters is that the
bytes are kept and addressable.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

# Extensions permitted in a stored filename. Anything else is stored
# without a suffix - a stored file must never be executable or
# interpretable by something that scans the directory.
SAFE_SUFFIXES = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".txt", ".md",
    ".html", ".htm", ".json", ".xml", ".epub",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff",
}


@dataclass(frozen=True)
class StoredObject:
    storage_path: str
    source_hash: str
    byte_size: int
    deduplicated: bool


class OriginalSourceStore:
    """Content-addressed storage for original uploads."""

    def __init__(self, root: Path | str | None = None) -> None:
        self._root = Path(
            root or os.environ.get("AIOL_SOURCE_STORE", "/var/lib/aiol/sources")
        )

    @property
    def root(self) -> Path:
        return self._root

    @staticmethod
    def _safe_suffix(filename: str) -> str:
        suffix = Path(Path(filename or "").name).suffix.lower()
        return suffix if suffix in SAFE_SUFFIXES else ""

    def _path_for(self, organization_id: UUID, owner_user_id: UUID, source_hash: str, suffix: str) -> Path:
        # Stable opaque UUID directories avoid email/username exposure and survive renames.
        tenant_root = self._root / str(organization_id)
        tenant_root = tenant_root / f"user_{owner_user_id}"
        return tenant_root / source_hash[:2] / f"{source_hash}{suffix}"

    def put(self, *, organization_id: UUID, owner_user_id: UUID, data: bytes, filename: str) -> StoredObject:
        """Stores bytes. Identical content is stored once.

        Written to a temporary name then renamed, so a crash mid-write
        cannot leave a truncated file at the content-addressed path where
        it would be mistaken for the real thing."""
        source_hash = hashlib.sha256(data).hexdigest()
        suffix = self._safe_suffix(filename)
        target = self._path_for(organization_id, owner_user_id, source_hash, suffix)

        tenant_root = self._root / str(organization_id)
        owner_root = tenant_root / f"user_{owner_user_id}"
        for directory in (tenant_root, owner_root, target.parent):
            if directory.is_symlink():
                raise PermissionError("Refusing a symbolic link in source storage directories.")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if directory.is_symlink():
                raise PermissionError("Refusing a symbolic link in source storage directories.")
            directory.chmod(0o700)
        if target.is_symlink():
            raise PermissionError("Refusing a symbolic link at the source storage path.")

        if target.exists() and target.stat().st_size == len(data):
            # Equal size alone does not establish integrity.
            with target.open("rb") as existing:
                existing_hash = hashlib.file_digest(existing, "sha256").hexdigest()
            if existing_hash == source_hash:
                return StoredObject(str(target), source_hash, len(data), deduplicated=True)
            # Repair corrupted content through the atomic write below.

        temporary = target.with_name(f".{target.name}.{uuid4().hex}.partial")
        temporary.write_bytes(data)
        # 0600: readable only by the service account.
        os.chmod(temporary, 0o600)
        temporary.replace(target)
        return StoredObject(str(target), source_hash, len(data), deduplicated=False)

    def get_for_owner(self, *, organization_id: UUID, owner_user_id: UUID,
                      storage_path: str) -> tuple[bytes, str]:
        """Read only the owner directory; migrate a valid legacy tenant-level file on first access."""
        resolved = Path(storage_path).resolve()
        tenant_root = (self._root / str(organization_id)).resolve()
        owner_root = (tenant_root / f"user_{owner_user_id}").resolve()
        if not resolved.is_relative_to(tenant_root) or not resolved.is_file():
            raise PermissionError("Refusing to read a source outside the authenticated tenant directory.")
        relative_hash_path = None
        if resolved.is_relative_to(owner_root):
            relative_hash_path = resolved.relative_to(owner_root)
            if len(relative_hash_path.parts) != 2:
                raise PermissionError("Refusing to read outside the owner content path.")
        else:
            legacy = resolved.relative_to(tenant_root)
            # Historical layout: tenant/hash-prefix/hash256[.suffix].
            if len(legacy.parts) != 2 or legacy.parts[0] != legacy.parts[1].split('.', 1)[0][:2]:
                raise PermissionError("Refusing to read another owner or an invalid source path.")
            relative_hash_path = legacy
        name_hash = relative_hash_path.parts[1].split('.', 1)[0].lower()
        if relative_hash_path.parts[0] != name_hash[:2]:
            raise PermissionError("Stored source hash prefix does not match its content path.")
        if len(name_hash) != 64 or any(ch not in '0123456789abcdef' for ch in name_hash):
            raise PermissionError("Stored source path does not contain a valid content hash.")
        data = resolved.read_bytes()
        actual_hash = hashlib.sha256(data).hexdigest()
        if actual_hash != name_hash:
            raise ValueError("Stored source bytes do not match their content-addressed path.")
        if resolved.is_relative_to(owner_root):
            return data, str(resolved)
        legacy_suffix = resolved.suffix.lower() if resolved.suffix.lower() in SAFE_SUFFIXES else ''
        migrated = self.put(organization_id=organization_id, owner_user_id=owner_user_id,
                           data=data, filename=f"source{legacy_suffix}")
        return data, migrated.storage_path

    def get(self, *, organization_id: UUID, owner_user_id: UUID, storage_path: str) -> bytes:
        """Read an original under the authenticated source owner directory."""
        return self.get_for_owner(organization_id=organization_id, owner_user_id=owner_user_id,
                                  storage_path=storage_path)[0]
    def delete_tenant(self, organization_id: UUID) -> None:
        shutil.rmtree(self._root / str(organization_id), ignore_errors=True)


_store: OriginalSourceStore | None = None


def get_store() -> OriginalSourceStore:
    global _store
    if _store is None:
        _store = OriginalSourceStore()
    return _store


def set_store(store: OriginalSourceStore) -> None:
    """Test seam so a temporary root can be injected."""
    global _store
    _store = store
