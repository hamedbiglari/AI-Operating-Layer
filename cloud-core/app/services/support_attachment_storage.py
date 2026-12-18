"""Private, per-account storage for support-ticket attachments.

Files are addressed only by opaque UUIDs and remain under an organization/user
directory. User-supplied names are metadata and never become filesystem paths.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from app.core.config import settings
from uuid import UUID, uuid4


class SupportAttachmentStore:
    def __init__(self, root: Path | str | None = None) -> None:
        self._root = Path(root or settings.AIOL_SUPPORT_ATTACHMENT_STORE)

    def _owner_path(
        self, organization_id: UUID, owner_user_id: UUID, attachment_id: UUID
    ) -> tuple[Path, Path, Path]:
        root = self._root.resolve()
        tenant = root / str(organization_id)
        owner = tenant / f"user_{owner_user_id}"
        path = owner / f"{attachment_id}.bin"
        if tenant.is_symlink() or owner.is_symlink():
            raise PermissionError("Attachment directories cannot be symbolic links.")
        resolved_tenant = tenant.resolve()
        resolved_owner = owner.resolve()
        if (
            not resolved_tenant.is_relative_to(root)
            or resolved_tenant == root
            or resolved_owner.parent != resolved_tenant
            or resolved_owner.name != owner.name
        ):
            raise PermissionError("Attachment owner path escaped its private directory.")
        return root, owner, path

    def put(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID, data: bytes,
    ) -> None:
        root, owner, path = self._owner_path(organization_id, owner_user_id, attachment_id)
        tenant = owner.parent
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        tenant.mkdir(parents=True, exist_ok=True, mode=0o700)
        if tenant.is_symlink() or not tenant.resolve().is_relative_to(root):
            raise PermissionError("Attachment tenant directory escaped the private storage root.")
        os.chmod(tenant, 0o700)
        owner.mkdir(parents=True, exist_ok=True, mode=0o700)
        if owner.is_symlink() or owner.resolve().parent != tenant.resolve():
            raise PermissionError("Attachment owner directory escaped its tenant.")
        os.chmod(owner, 0o700)
        temporary = owner / f".{attachment_id}.{uuid4().hex}.partial"
        try:
            with temporary.open("xb") as target:
                target.write(data)
                target.flush()
                os.fsync(target.fileno())
            os.chmod(temporary, 0o600)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def get(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID,
    ) -> bytes:
        root, owner, path = self._owner_path(organization_id, owner_user_id, attachment_id)
        resolved_owner = owner.resolve()
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(resolved_owner) or not resolved.is_relative_to(root):
            raise PermissionError("Refusing to read an attachment outside its owner directory.")
        if resolved.name != f"{attachment_id}.bin":
            raise PermissionError("Attachment path does not match its opaque identifier.")
        return resolved.read_bytes()

    def delete_owner(self, organization_id: UUID, owner_user_id: UUID) -> bool:
        root = self._root.resolve()
        owner = root / str(organization_id) / f"user_{owner_user_id}"
        try:
            resolved = owner.resolve(strict=True)
        except FileNotFoundError:
            return False
        tenant = root / str(organization_id)
        if (
            owner.is_symlink()
            or resolved.parent != tenant.resolve()
            or resolved.name != owner.name
            or not resolved.is_relative_to(root)
        ):
            raise PermissionError("Refusing to delete outside a private support owner directory.")
        shutil.rmtree(resolved)
        return True

    def delete(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID,
    ) -> bool:
        root, owner, path = self._owner_path(organization_id, owner_user_id, attachment_id)
        try:
            resolved = path.resolve(strict=True)
        except FileNotFoundError:
            return False
        if not resolved.is_relative_to(owner.resolve()) or not resolved.is_relative_to(root):
            raise PermissionError("Refusing to delete an attachment outside its owner directory.")
        if resolved.name != f"{attachment_id}.bin":
            raise PermissionError("Attachment path does not match its opaque identifier.")
        resolved.unlink()
        return True


_store: SupportAttachmentStore | None = None


def get_support_attachment_store() -> SupportAttachmentStore:
    global _store
    if _store is None:
        _store = SupportAttachmentStore()
    return _store


def set_support_attachment_store(store: SupportAttachmentStore) -> None:
    """Inject an isolated filesystem store in tests."""
    global _store
    _store = store
