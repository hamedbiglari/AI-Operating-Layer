"""Private, per-account storage for support-ticket attachments.

Files are addressed only by opaque UUIDs and remain under an organization/user
directory. User-supplied names are metadata and never become filesystem paths.

Transactional publication uses three coordinated artifacts:

* a private transaction ref (hard link) under ``.staging``;
* a bounded committed ref under ``.committed`` once a transaction commits;
* a database marker row inserted in the same transaction as attachment metadata.

Rollback removes only the transaction's own ref, then removes the final path
only when no committed ref, active ref, or independent replacement remains.
Recovery resolves staged refs from the durable database marker after a crash
or an ambiguous commit outcome.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
from itertools import islice
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.engine import Engine

from app.core.config import settings
from app.models.support_attachment_publish import SupportAttachmentPublishOp

def _load_fcntl():
    try:
        import fcntl
        return fcntl
    except ImportError:
        return None


fcntl = _load_fcntl()


logger = logging.getLogger(__name__)


class SupportAttachmentStore:
    def __init__(self, root: Path | str | None = None) -> None:
        self._root = Path(root or settings.AIOL_SUPPORT_ATTACHMENT_STORE)

    def _resolved_root(self) -> Path:
        """Resolve storage paths with Windows extended-length support."""
        root = self._root
        if os.name == "nt":
            absolute = os.path.abspath(os.fspath(root))
            if not absolute.startswith("\\\\?\\"):
                if absolute.startswith("\\\\"):
                    absolute = "\\\\?\\UNC\\" + absolute[2:]
                else:
                    absolute = "\\\\?\\" + absolute
            root = Path(absolute)
        return root.resolve()

    def _owner_path(
        self, organization_id: UUID, owner_user_id: UUID, attachment_id: UUID
    ) -> tuple[Path, Path, Path]:
        root = self._resolved_root()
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

    def _staging_directory(self, *, create: bool) -> Path:
        root = self._resolved_root()
        staging = root / ".staging"
        if staging.is_symlink():
            raise PermissionError("Attachment staging directory cannot be a symbolic link.")
        if create:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(root, 0o700)
            staging.mkdir(exist_ok=True, mode=0o700)
            os.chmod(staging, 0o700)
        if staging.exists():
            resolved = staging.resolve()
            if resolved != staging or not resolved.is_relative_to(root):
                raise PermissionError("Attachment staging directory escaped its root.")
        return staging

    def _committed_directory(
        self, organization_id: UUID, owner_user_id: UUID, *, create: bool
    ) -> Path:
        root = self._resolved_root()
        base = root / ".committed"
        tenant = base / str(organization_id)
        committed = tenant / f"user_{owner_user_id}"
        if base.is_symlink() or tenant.is_symlink() or committed.is_symlink():
            raise PermissionError("Attachment committed directory cannot be a symbolic link.")
        if create:
            committed.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(committed, 0o700)
        if committed.exists():
            resolved = committed.resolve()
            if resolved != committed or not resolved.is_relative_to(root):
                raise PermissionError("Attachment committed directory escaped its root.")
        return committed

    def _committed_ref(
        self, organization_id: UUID, owner_user_id: UUID, attachment_id: UUID, digest: str
    ) -> Path:
        directory = self._committed_directory(
            organization_id, owner_user_id, create=False
        )
        return directory / f"{attachment_id}.{digest}.ref"

    def _ensure_owner_directories(
        self, organization_id: UUID, owner_user_id: UUID, attachment_id: UUID
    ) -> tuple[Path, Path, Path]:
        root, owner, path = self._owner_path(
            organization_id, owner_user_id, attachment_id
        )
        tenant = owner.parent
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        tenant.mkdir(exist_ok=True, mode=0o700)
        if (
            tenant.is_symlink()
            or tenant.resolve() != tenant
            or not tenant.resolve().is_relative_to(root)
        ):
            raise PermissionError("Attachment tenant directory escaped the private storage root.")
        os.chmod(tenant, 0o700)
        owner.mkdir(exist_ok=True, mode=0o700)
        if (
            owner.is_symlink()
            or owner.resolve() != owner
            or owner.resolve().parent != tenant.resolve()
        ):
            raise PermissionError("Attachment owner directory escaped its tenant.")
        os.chmod(owner, 0o700)
        return root, owner, path

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        try:
            descriptor = os.open(path, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(descriptor)
        except OSError:
            pass
        finally:
            os.close(descriptor)

    @staticmethod
    def _read_regular_file(path: Path) -> bytes:
        try:
            before = path.lstat()
        except FileNotFoundError:
            raise
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise PermissionError("Unsafe attachment file.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            opened = os.fstat(descriptor)
            if (
                opened.st_dev != before.st_dev
                or opened.st_ino != before.st_ino
                or not stat.S_ISREG(opened.st_mode)
            ):
                raise PermissionError("Attachment file changed during read.")
            return SupportAttachmentStore._read_descriptor(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _read_descriptor(descriptor: int) -> bytes:
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)

    def _existing_digest(self, path: Path, digest: str) -> bool | None:
        try:
            data = self._read_regular_file(path)
        except FileNotFoundError:
            return None
        if hashlib.sha256(data).hexdigest() == digest:
            return True
        raise ValueError("An attachment ID already contains different bytes")

    @staticmethod
    def _lock_descriptor(descriptor: int) -> None:
        if fcntl is not None:
            fcntl.flock(descriptor, fcntl.LOCK_EX)

    @staticmethod
    def _try_lock_descriptor(descriptor: int) -> bool:
        if fcntl is None:
            return True
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    @staticmethod
    def _staging_name(
        op_id: UUID,
        organization_id: UUID,
        owner_user_id: UUID,
        attachment_id: UUID,
        *,
        created: bool,
    ) -> str:
        mode = "c" if created else "a"
        return (
            f"{op_id}__{organization_id}__{owner_user_id}__{attachment_id}__{mode}.stage"
        )

    @staticmethod
    def _parse_staging_name(
        name: str,
    ) -> tuple[UUID, UUID, UUID, UUID, bool] | None:
        if not name.endswith(".stage"):
            return None
        parts = name[:-6].split("__")
        if len(parts) != 5 or parts[4] not in {"c", "a"}:
            return None
        try:
            return (
                UUID(parts[0]),
                UUID(parts[1]),
                UUID(parts[2]),
                UUID(parts[3]),
                parts[4] == "c",
            )
        except ValueError:
            return None

    @staticmethod
    def _remove_path(path: Path) -> None:
        path.unlink(missing_ok=True)

    def _write_staging(self, staging: Path, data: bytes) -> None:
        with staging.open("xb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        os.chmod(staging, 0o600)
        self._fsync_directory(staging.parent)

    @staticmethod
    def _lock_path(staging: Path) -> Path:
        return staging.with_name(staging.name[:-6] + ".lock")

    @staticmethod
    def _open_lock_file(path: Path) -> int:
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags, 0o600)
        os.chmod(path, 0o600)
        return descriptor

    @classmethod
    def _release_lock(cls, descriptor: int, path: Path) -> None:
        try:
            cls._remove_path(path)
        finally:
            os.close(descriptor)

    def _create_committed_ref(
        self,
        organization_id: UUID,
        owner_user_id: UUID,
        attachment_id: UUID,
        digest: str,
        final: Path,
    ) -> Path:
        directory = self._committed_directory(
            organization_id, owner_user_id, create=True
        )
        committed_ref = directory / f"{attachment_id}.{digest}.ref"
        final_stat = final.lstat()
        try:
            ref_stat = committed_ref.lstat()
        except FileNotFoundError:
            ref_stat = None
        if ref_stat is not None:
            if (
                stat.S_ISLNK(ref_stat.st_mode)
                or not stat.S_ISREG(ref_stat.st_mode)
                or ref_stat.st_dev != final_stat.st_dev
                or ref_stat.st_ino != final_stat.st_ino
            ):
                raise PermissionError("Unsafe committed attachment ref.")
            return committed_ref
        temporary = directory / f".{attachment_id}.{uuid4().hex}.ref"
        try:
            os.link(final, temporary)
            os.replace(temporary, committed_ref)
        finally:
            temporary.unlink(missing_ok=True)
        self._fsync_directory(directory)
        return committed_ref

    def _finalize_publish(
        self,
        *,
        staging: Path,
        organization_id: UUID,
        owner_user_id: UUID,
        attachment_id: UUID,
        digest: str,
        inode: tuple[int, int],
    ) -> None:
        _, _, final = self._ensure_owner_directories(
            organization_id, owner_user_id, attachment_id
        )
        try:
            final_stat = final.lstat()
        except FileNotFoundError:
            final_stat = None
        if final_stat is None:
            try:
                os.link(staging, final)
                final_stat = final.lstat()
            except FileExistsError:
                final_stat = final.lstat()
        if stat.S_ISLNK(final_stat.st_mode) or not stat.S_ISREG(final_stat.st_mode):
            raise PermissionError("Unsafe final attachment path.")
        if (final_stat.st_dev, final_stat.st_ino) != inode:
            data = self._read_regular_file(final)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("An attachment ID already contains different bytes")
        self._create_committed_ref(
            organization_id, owner_user_id, attachment_id, digest, final
        )
        self._remove_path(staging)

    def _rollback_publish(
        self,
        *,
        staging: Path,
        organization_id: UUID,
        owner_user_id: UUID,
        attachment_id: UUID,
        digest: str,
        inode: tuple[int, int],
    ) -> None:
        self._remove_path(staging)
        try:
            committed_ref = self._committed_ref(
                organization_id, owner_user_id, attachment_id, digest
            )
            if committed_ref.exists():
                return
        except PermissionError:
            return
        _, _, final = self._owner_path(
            organization_id, owner_user_id, attachment_id
        )
        try:
            final_stat = final.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(final_stat.st_mode) or not stat.S_ISREG(final_stat.st_mode):
            return
        if (final_stat.st_dev, final_stat.st_ino) != inode:
            return
        if final_stat.st_nlink > 1:
            return
        try:
            data = self._read_regular_file(final)
        except (FileNotFoundError, PermissionError):
            return
        if hashlib.sha256(data).hexdigest() != digest:
            return
        final.unlink(missing_ok=True)

    def _delete_publish_op(self, session, op_id: UUID) -> None:
        bind = session.get_bind()
        statement = delete(SupportAttachmentPublishOp).where(
            SupportAttachmentPublishOp.id == op_id
        )
        try:
            if isinstance(bind, Engine):
                with bind.begin() as connection:
                    connection.execute(statement)
            else:
                bind.execute(statement)
        except Exception as exc:
            logger.error(
                "Could not remove attachment publish marker: %s",
                type(exc).__name__,
            )

    def _remove_committed_refs(
        self, organization_id: UUID, owner_user_id: UUID, attachment_id: UUID
    ) -> None:
        try:
            directory = self._committed_directory(
                organization_id, owner_user_id, create=False
            )
        except PermissionError:
            return
        if not directory.exists():
            return
        for ref in directory.glob(f"{attachment_id}.*.ref"):
            try:
                if not ref.is_symlink():
                    ref.unlink(missing_ok=True)
            except OSError:
                continue

    def put(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID, data: bytes,
    ) -> None:
        root, owner, path = self._ensure_owner_directories(
            organization_id, owner_user_id, attachment_id
        )
        temporary = owner / f".{attachment_id}.{uuid4().hex}.partial"
        try:
            with temporary.open("xb") as target:
                target.write(data)
                target.flush()
                os.fsync(target.fileno())
            os.chmod(temporary, 0o600)
            temporary.replace(path)
            self._fsync_directory(owner)
            self._remove_committed_refs(
                organization_id, owner_user_id, attachment_id
            )
            self._create_committed_ref(
                organization_id,
                owner_user_id,
                attachment_id,
                hashlib.sha256(data).hexdigest(),
                path,
            )
        finally:
            temporary.unlink(missing_ok=True)

    def restore_transactionally(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID, data: bytes, journal,
    ) -> bool:
        """Stage new bytes and coordinate publication with the transaction."""
        if fcntl is None:
            raise RuntimeError("Transactional attachment storage requires supported file locking.")
        session = journal.session
        if session.get_transaction() is None:
            raise RuntimeError("Active transaction required")

        _, _, final = self._ensure_owner_directories(
            organization_id, owner_user_id, attachment_id
        )
        digest = hashlib.sha256(data).hexdigest()
        existing = self._existing_digest(final, digest)
        created = existing is not True
        staging_directory = self._staging_directory(create=True)
        op_id = uuid4()
        staging = staging_directory / self._staging_name(
            op_id,
            organization_id,
            owner_user_id,
            attachment_id,
            created=created,
        )
        lock_path = self._lock_path(staging)
        lock_descriptor: int | None = None
        inode: tuple[int, int] | None = None
        try:
            lock_descriptor = self._open_lock_file(lock_path)
            self._lock_descriptor(lock_descriptor)
            if existing is True:
                os.link(final, staging)
            else:
                self._write_staging(staging, data)
                try:
                    os.link(staging, final)
                except FileExistsError:
                    self._remove_path(staging)
                    if self._existing_digest(final, digest) is not True:
                        raise
                    os.link(final, staging)
            entry = staging.lstat()
            inode = (entry.st_dev, entry.st_ino)
            session.add(
                SupportAttachmentPublishOp(
                    id=op_id,
                    organization_id=organization_id,
                    owner_user_id=owner_user_id,
                    attachment_id=attachment_id,
                    sha256=digest,
                    byte_size=len(data),
                    state="pending",
                )
            )
            session.flush()

            def undo():
                try:
                    self._rollback_publish(
                        staging=staging,
                        organization_id=organization_id,
                        owner_user_id=owner_user_id,
                        attachment_id=attachment_id,
                        digest=digest,
                        inode=inode,
                    )
                finally:
                    self._release_lock(lock_descriptor, lock_path)

            def commit():
                try:
                    self._finalize_publish(
                        staging=staging,
                        organization_id=organization_id,
                        owner_user_id=owner_user_id,
                        attachment_id=attachment_id,
                        digest=digest,
                        inode=inode,
                    )
                    self._delete_publish_op(session, op_id)
                finally:
                    self._release_lock(lock_descriptor, lock_path)

            def release():
                self._release_lock(lock_descriptor, lock_path)

            journal.register(undo, commit, release)
        except Exception:
            try:
                if inode is not None and staging.exists():
                    self._rollback_publish(
                        staging=staging,
                        organization_id=organization_id,
                        owner_user_id=owner_user_id,
                        attachment_id=attachment_id,
                        digest=digest,
                        inode=inode,
                    )
                else:
                    self._remove_path(staging)
            finally:
                if lock_descriptor is not None:
                    self._release_lock(lock_descriptor, lock_path)
            raise
        return existing is not True

    def recover(self, session) -> dict[str, int]:
        """Resolve staged files from durable database markers."""
        if fcntl is None:
            raise RuntimeError("Transactional attachment storage requires supported file locking.")
        counts = {"published": 0, "adopted": 0, "removed": 0, "conflicts": 0}
        staging_directory = self._staging_directory(create=False)
        if not staging_directory.exists():
            return counts

        for staging in islice(staging_directory.iterdir(), 1000):
            if not staging.name.endswith(".stage"):
                continue
            parsed = self._parse_staging_name(staging.name)
            if parsed is None:
                continue
            op_id, parsed_org, parsed_owner, parsed_attachment, _created = parsed
            lock_path = self._lock_path(staging)
            try:
                lock_descriptor = self._open_lock_file(lock_path)
            except (FileNotFoundError, PermissionError, OSError):
                continue
            acquired = False
            try:
                acquired = self._try_lock_descriptor(lock_descriptor)
                if not acquired:
                    continue
                try:
                    descriptor = os.open(staging, os.O_RDONLY | getattr(os, "O_BINARY", 0))
                except FileNotFoundError:
                    continue
                try:
                    entry = os.fstat(descriptor)
                    if not stat.S_ISREG(entry.st_mode):
                        continue
                    data = self._read_descriptor(descriptor)
                    digest = hashlib.sha256(data).hexdigest()
                    row = session.get(SupportAttachmentPublishOp, op_id)
                    if row is None:
                        self._rollback_publish(
                            staging=staging,
                            organization_id=parsed_org,
                            owner_user_id=parsed_owner,
                            attachment_id=parsed_attachment,
                            digest=digest,
                            inode=(entry.st_dev, entry.st_ino),
                        )
                        counts["removed"] += 1
                        continue
                    if len(data) != row.byte_size or digest != row.sha256:
                        counts["conflicts"] += 1
                        continue
                    try:
                        self._finalize_publish(
                            staging=staging,
                            organization_id=row.organization_id,
                            owner_user_id=row.owner_user_id,
                            attachment_id=row.attachment_id,
                            digest=row.sha256,
                            inode=(entry.st_dev, entry.st_ino),
                        )
                    except (PermissionError, ValueError):
                        counts["conflicts"] += 1
                        continue
                    counts["published"] += 1
                    session.delete(row)
                finally:
                    os.close(descriptor)
            finally:
                if acquired:
                    self._remove_path(lock_path)
                os.close(lock_descriptor)

        rows = session.scalars(
            select(SupportAttachmentPublishOp)
            .order_by(SupportAttachmentPublishOp.created_at)
            .limit(1000)
        ).all()
        for row in rows:
            candidates = list(
                staging_directory.glob(
                    f"{row.id}__{row.organization_id}__{row.owner_user_id}__{row.attachment_id}__*.stage"
                )
            )
            if candidates:
                continue
            try:
                _, _, final = self._owner_path(
                    row.organization_id, row.owner_user_id, row.attachment_id
                )
                if self._existing_digest(final, row.sha256) is not True:
                    continue
                committed_ref = self._committed_ref(
                    row.organization_id,
                    row.owner_user_id,
                    row.attachment_id,
                    row.sha256,
                )
                if not committed_ref.exists():
                    continue
            except (FileNotFoundError, PermissionError, ValueError):
                continue
            session.delete(row)

        session.commit()
        return counts

    def get(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID,
    ) -> bytes:
        _, _, path = self._owner_path(
            organization_id, owner_user_id, attachment_id
        )
        if path.is_symlink():
            raise PermissionError("Refusing to read a symbolic-link attachment.")
        return self._read_regular_file(path)

    def delete_owner(self, organization_id: UUID, owner_user_id: UUID) -> bool:
        root = self._resolved_root()
        tenant = root / str(organization_id)
        owner = tenant / f"user_{owner_user_id}"

        if tenant.is_symlink() or owner.is_symlink():
            raise PermissionError(
                "Attachment directories cannot be symbolic links."
            )

        try:
            resolved = owner.resolve(strict=True)
        except FileNotFoundError:
            resolved = None

        if resolved is not None:
            if (
                tenant.is_symlink()
                or owner.is_symlink()
                or tenant.resolve() != tenant
                or resolved.parent != tenant
                or resolved.name != owner.name
                or not resolved.is_relative_to(root)
            ):
                raise PermissionError(
                    "Refusing to delete outside a private support owner directory."
                )
            shutil.rmtree(resolved)

        try:
            committed = self._committed_directory(
                organization_id, owner_user_id, create=False
            )
            if committed.exists() and not committed.is_symlink():
                shutil.rmtree(committed)
        except PermissionError:
            pass
        return resolved is not None

    def delete(
        self, *, organization_id: UUID, owner_user_id: UUID,
        attachment_id: UUID, expected_sha256: str | None = None,
    ) -> bool:
        _, _, path = self._owner_path(
            organization_id, owner_user_id, attachment_id
        )
        try:
            entry = path.lstat()
        except FileNotFoundError:
            self._remove_committed_refs(
                organization_id, owner_user_id, attachment_id
            )
            return False
        if stat.S_ISLNK(entry.st_mode) or not stat.S_ISREG(entry.st_mode):
            raise PermissionError(
                "Refusing to delete an unsafe attachment path."
            )
        if expected_sha256 is not None:
            data = self._read_regular_file(path)
            if hashlib.sha256(data).hexdigest() != expected_sha256:
                return False
        path.unlink()
        self._fsync_directory(path.parent)
        self._remove_committed_refs(
            organization_id, owner_user_id, attachment_id
        )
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