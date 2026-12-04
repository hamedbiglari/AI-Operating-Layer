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

    <root>/<organization_id>/<username>--<owner_user_id>/<sha256[:2]>/<sha256>[.ext]

Content-addressed within one account, so identical bytes are deduplicated
only for the same owner. The stable user UUID is part of the account
directory, preventing username collisions from joining two accounts. The
uploaded filename is NEVER part of the path — it is recorded as data.

This is a filesystem backend behind a narrow interface. An object-store
implementation slots in without touching callers; what matters is that the
bytes are kept and addressable.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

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

    @staticmethod
    def _owner_directory(owner_username: str, owner_user_id: UUID) -> str:
        # The registered login name is currently the email address. Keep
        # only a short, filesystem-safe local-part label; the UUID remains
        # the authoritative and collision-proof owner identity.
        local_part = (owner_username or "").split("@", 1)[0].strip().casefold()
        slug = re.sub(r"[^a-z0-9_-]+", "-", local_part).strip("-_")[:48]
        return f"{slug or 'user'}--{owner_user_id}"

    def ensure_account(self, *, organization_id: UUID, owner_user_id: UUID, owner_username: str) -> Path:
        tenant = self._root / str(organization_id)
        account = tenant / self._owner_directory(owner_username, owner_user_id)
        for directory in (tenant, account, account / "trash"):
            if directory.is_symlink():
                raise PermissionError("Unexpected symbolic link in account storage")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory.chmod(0o700)
        return account

    def _path_for(
        self, organization_id: UUID, owner_user_id: UUID,
        owner_username: str, source_hash: str, suffix: str,
    ) -> Path:
        owner_directory = self._owner_directory(owner_username, owner_user_id)
        return (
            self._root / str(organization_id) / owner_directory
            / source_hash[:2] / f"{source_hash}{suffix}"
        )

    def put(
        self, *, organization_id: UUID, owner_user_id: UUID, owner_username: str,
        data: bytes, filename: str,
    ) -> StoredObject:
        """Store bytes inside the owning account's directory.

        Content deduplication stops at the account boundary. Directories
        are private to the service account, and the file itself is 0600.
        Writes use a temporary name followed by an atomic rename."""
        source_hash = hashlib.sha256(data).hexdigest()
        suffix = self._safe_suffix(filename)
        target = self._path_for(
            organization_id, owner_user_id, owner_username, source_hash, suffix
        )
        self.ensure_account(organization_id=organization_id, owner_user_id=owner_user_id,
                            owner_username=owner_username)
        target.parent.mkdir(mode=0o700, exist_ok=True)

        if target.exists() and target.stat().st_size == len(data):
            return StoredObject(str(target), source_hash, len(data), deduplicated=True)

        temporary = target.with_name(f".{target.name}.partial")
        temporary.write_bytes(data)
        os.chmod(temporary, 0o600)
        temporary.replace(target)
        return StoredObject(str(target), source_hash, len(data), deduplicated=False)

    def is_user_path(
        self, *, organization_id: UUID, owner_user_id: UUID, storage_path: str
    ) -> bool:
        """Whether a path has the expected account-scoped content-addressed layout."""
        resolved = Path(storage_path).resolve()
        tenant_root = (self._root / str(organization_id)).resolve()
        try:
            parts = resolved.relative_to(tenant_root).parts
        except ValueError:
            return False
        if len(parts) != 3 or not parts[0].endswith(f"--{owner_user_id}"):
            return False
        prefix, filename = parts[1], parts[2]
        digest = filename.split(".", 1)[0]
        return (
            len(prefix) == 2
            and all(char in "0123456789abcdef" for char in prefix)
            and len(digest) == 64
            and all(char in "0123456789abcdef" for char in digest)
            and digest[:2] == prefix
        )

    def get(
        self, *, organization_id: UUID, owner_user_id: UUID, storage_path: str
    ) -> bytes:
        """Read an original only from the caller's account directory.

        Old organization-only paths deliberately fail closed. They must be
        re-homed with the explicit migration command before the new reader
        can serve them."""
        if not self.is_user_path(
            organization_id=organization_id,
            owner_user_id=owner_user_id,
            storage_path=storage_path,
        ):
            raise PermissionError(
                "Refusing to read a source outside the caller's account directory."
            )
        resolved = Path(storage_path).resolve()
        if not resolved.is_file():
            raise FileNotFoundError(storage_path)
        return resolved.read_bytes()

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
