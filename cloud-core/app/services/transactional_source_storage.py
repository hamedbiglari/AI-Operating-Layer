"""Transactional publication for content-addressed original-source files."""

from __future__ import annotations

import hashlib
import os
import stat
from itertools import islice
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.engine import Engine

from app.ingestion.storage import StoredObject
from app.models.original_source_publish import OriginalSourcePublishOp

def _load_fcntl():
    try:
        import fcntl
        return fcntl
    except ImportError:
        return None


fcntl = _load_fcntl()


def _root(store) -> Path:
    return Path(store.root).resolve()


def _staging_directory(store, *, create: bool) -> Path:
    root = _root(store)
    staging = root / ".staging"
    if staging.is_symlink():
        raise PermissionError("Source staging directory cannot be a symbolic link.")
    if create:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        staging.mkdir(exist_ok=True, mode=0o700)
        os.chmod(staging, 0o700)
    if staging.exists():
        resolved = staging.resolve()
        if resolved != staging or not resolved.is_relative_to(root):
            raise PermissionError("Source staging directory escaped its root.")
    return staging


def _committed_directory(store, organization_id: UUID, owner_user_id: UUID, *, create: bool) -> Path:
    root = _root(store)
    base = root / ".committed"
    tenant = base / str(organization_id)
    owner = tenant / f"user_{owner_user_id}"
    if base.is_symlink() or tenant.is_symlink() or owner.is_symlink():
        raise PermissionError("Source committed directory cannot be a symbolic link.")
    if create:
        owner.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(owner, 0o700)
    if owner.exists():
        resolved = owner.resolve()
        if resolved != owner or not resolved.is_relative_to(root):
            raise PermissionError("Source committed directory escaped its root.")
    return owner


def _staging_name(op_id: UUID, organization_id: UUID, owner_user_id: UUID, digest: str, suffix: str, *, created: bool) -> str:
    safe_suffix = suffix.lstrip(".") or "none"
    mode = "c" if created else "a"
    return f"{op_id}__{organization_id}__{owner_user_id}__{digest}__{safe_suffix}__{mode}.stage"


def _parse_staging_name(name: str):
    if not name.endswith(".stage"):
        return None
    parts = name[:-6].split("__")
    if len(parts) != 6 or parts[5] not in {"c", "a"}:
        return None
    try:
        suffix = "" if parts[4] == "none" else f".{parts[4]}"
        return UUID(parts[0]), UUID(parts[1]), UUID(parts[2]), parts[3], suffix, parts[5] == "c"
    except ValueError:
        return None


def _lock_path(staging: Path) -> Path:
    return staging.with_name(staging.name[:-6] + ".lock")


def _open_lock_file(path: Path) -> int:
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    os.chmod(path, 0o600)
    return descriptor


def _lock(descriptor: int) -> None:
    if fcntl is not None:
        fcntl.flock(descriptor, fcntl.LOCK_EX)


def _try_lock(descriptor: int) -> bool:
    if fcntl is None:
        return True
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _release_lock(descriptor: int, path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    finally:
        os.close(descriptor)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except FileNotFoundError:
        return


def _read_regular(path: Path) -> bytes:
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise PermissionError("Unsafe source file.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if opened.st_dev != before.st_dev or opened.st_ino != before.st_ino or not stat.S_ISREG(opened.st_mode):
            raise PermissionError("Source file changed during read.")
        chunks = []
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _existing_digest(path: Path, digest: str) -> bool | None:
    try:
        data = _read_regular(path)
    except FileNotFoundError:
        return None
    if hashlib.sha256(data).hexdigest() == digest:
        return True
    raise ValueError("An original source already contains different bytes")


def _write_staging(staging: Path, data: bytes) -> None:
    with staging.open("xb") as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())
    os.chmod(staging, 0o600)


def _committed_ref(store, organization_id: UUID, owner_user_id: UUID, digest: str, suffix: str) -> Path:
    directory = _committed_directory(store, organization_id, owner_user_id, create=False)
    return directory / f"{digest}{suffix}.ref"


def _ensure_committed_ref(store, organization_id: UUID, owner_user_id: UUID, digest: str, suffix: str, target: Path) -> Path:
    directory = _committed_directory(store, organization_id, owner_user_id, create=True)
    ref = directory / f"{digest}{suffix}.ref"
    target_stat = target.lstat()
    try:
        ref_stat = ref.lstat()
    except FileNotFoundError:
        ref_stat = None
    if ref_stat is not None:
        if (
            stat.S_ISLNK(ref_stat.st_mode)
            or not stat.S_ISREG(ref_stat.st_mode)
            or ref_stat.st_dev != target_stat.st_dev
            or ref_stat.st_ino != target_stat.st_ino
        ):
            raise PermissionError("Unsafe committed source ref.")
        return ref
    temporary = directory / f".{digest}.{uuid4().hex}.ref"
    try:
        os.link(target, temporary)
        os.replace(temporary, ref)
    finally:
        temporary.unlink(missing_ok=True)
    return ref


def _finalize(*, staging: Path, organization_id: UUID, owner_user_id: UUID, digest: str, suffix: str, target: Path, store, inode: tuple[int, int]) -> None:
    try:
        target_stat = target.lstat()
    except FileNotFoundError:
        target_stat = None
    if target_stat is None:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(staging, target)
            target_stat = target.lstat()
        except FileExistsError:
            target_stat = target.lstat()
    if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(target_stat.st_mode):
        raise PermissionError("Unsafe final source path.")
    if (target_stat.st_dev, target_stat.st_ino) != inode:
        if _existing_digest(target, digest) is not True:
            raise ValueError("An original source already contains different bytes")
    _ensure_committed_ref(store, organization_id, owner_user_id, digest, suffix, target)
    _remove(staging)


def _rollback(*, staging: Path, organization_id: UUID, owner_user_id: UUID, digest: str, suffix: str, target: Path, store, inode: tuple[int, int]) -> None:
    _remove(staging)
    try:
        ref = _committed_ref(store, organization_id, owner_user_id, digest, suffix)
        if ref.exists():
            return
    except PermissionError:
        return
    try:
        target_stat = target.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(target_stat.st_mode):
        return
    if (target_stat.st_dev, target_stat.st_ino) != inode or target_stat.st_nlink > 1:
        return
    try:
        data = _read_regular(target)
    except (FileNotFoundError, PermissionError):
        return
    if hashlib.sha256(data).hexdigest() != digest:
        return
    try:
        target.unlink()
    except FileNotFoundError:
        return


def _delete_op(session, op_id: UUID) -> None:
    bind = session.get_bind()
    statement = delete(OriginalSourcePublishOp).where(OriginalSourcePublishOp.id == op_id)
    try:
        if isinstance(bind, Engine):
            with bind.begin() as connection:
                connection.execute(statement)
        else:
            bind.execute(statement)
    except Exception:
        return


def restore_original_source_transactionally(store, *, organization_id: UUID, owner_user_id: UUID, data: bytes, filename: str, journal) -> StoredObject:
    session = journal.session
    if session.get_transaction() is None:
        raise RuntimeError("Active transaction required")
    digest = hashlib.sha256(data).hexdigest()
    suffix = store._safe_suffix(filename)
    target = store._path_for(organization_id, owner_user_id, digest, suffix)
    existing = _existing_digest(target, digest)
    created = existing is not True
    staging_directory = _staging_directory(store, create=True)
    op_id = uuid4()
    staging = staging_directory / _staging_name(op_id, organization_id, owner_user_id, digest, suffix, created=created)
    lock_path = _lock_path(staging)
    lock_descriptor = None
    inode = None
    try:
        lock_descriptor = _open_lock_file(lock_path)
        _lock(lock_descriptor)
        if existing is True:
            os.link(target, staging)
        else:
            _write_staging(staging, data)
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(staging, target)
            except FileExistsError:
                _remove(staging)
                if _existing_digest(target, digest) is not True:
                    raise
                created = False
                os.link(target, staging)
        entry = staging.lstat()
        inode = (entry.st_dev, entry.st_ino)
        session.add(
            OriginalSourcePublishOp(
                id=op_id,
                organization_id=organization_id,
                owner_user_id=owner_user_id,
                source_hash=digest,
                suffix=suffix,
                storage_path=str(target),
                byte_size=len(data),
                state="pending",
            )
        )
        session.flush()

        def undo():
            try:
                if created:
                    _rollback(staging=staging, organization_id=organization_id, owner_user_id=owner_user_id, digest=digest, suffix=suffix, target=target, store=store, inode=inode)
                else:
                    _remove(staging)
            finally:
                _release_lock(lock_descriptor, lock_path)

        def commit():
            try:
                _finalize(staging=staging, organization_id=organization_id, owner_user_id=owner_user_id, digest=digest, suffix=suffix, target=target, store=store, inode=inode)
                _delete_op(session, op_id)
            finally:
                _release_lock(lock_descriptor, lock_path)

        journal.register(undo, commit)
    except Exception:
        try:
            if created and inode is not None and staging.exists():
                _rollback(staging=staging, organization_id=organization_id, owner_user_id=owner_user_id, digest=digest, suffix=suffix, target=target, store=store, inode=inode)
            else:
                _remove(staging)
        finally:
            if lock_descriptor is not None:
                _release_lock(lock_descriptor, lock_path)
        raise
    return StoredObject(str(target), digest, len(data), deduplicated=not created)


def recover_original_source_publications(store, session) -> dict[str, int]:
    counts = {"published": 0, "adopted": 0, "removed": 0, "conflicts": 0}
    staging_directory = _staging_directory(store, create=False)
    if not staging_directory.exists():
        return counts
    for staging in islice(staging_directory.iterdir(), 1000):
        parsed = _parse_staging_name(staging.name)
        if parsed is None:
            continue
        op_id, parsed_org, parsed_owner, digest, suffix, parsed_created = parsed
        lock_path = _lock_path(staging)
        try:
            lock_descriptor = _open_lock_file(lock_path)
        except (FileNotFoundError, PermissionError, OSError):
            continue
        acquired = False
        try:
            acquired = _try_lock(lock_descriptor)
            if not acquired:
                continue
            try:
                descriptor = os.open(staging, os.O_RDONLY)
            except FileNotFoundError:
                continue
            try:
                entry = os.fstat(descriptor)
                if not stat.S_ISREG(entry.st_mode):
                    continue
                data = os.read(descriptor, 268435457)
                actual = hashlib.sha256(data).hexdigest()
                row = session.get(OriginalSourcePublishOp, op_id)
                if row is None:
                    target = store._path_for(parsed_org, parsed_owner, digest, suffix)
                    if parsed_created:
                        _rollback(staging=staging, organization_id=parsed_org, owner_user_id=parsed_owner, digest=digest, suffix=suffix, target=target, store=store, inode=(entry.st_dev, entry.st_ino))
                    else:
                        _remove(staging)
                    counts["removed"] += 1
                    continue
                if len(data) != row.byte_size or actual != row.source_hash:
                    counts["conflicts"] += 1
                    continue
                target = Path(row.storage_path)
                try:
                    _finalize(staging=staging, organization_id=row.organization_id, owner_user_id=row.owner_user_id, digest=row.source_hash, suffix=row.suffix, target=target, store=store, inode=(entry.st_dev, entry.st_ino))
                except (PermissionError, ValueError):
                    counts["conflicts"] += 1
                    continue
                counts["published"] += 1
                session.delete(row)
            finally:
                os.close(descriptor)
        finally:
            if acquired:
                _remove(lock_path)
            os.close(lock_descriptor)
    rows = session.scalars(select(OriginalSourcePublishOp).order_by(OriginalSourcePublishOp.created_at).limit(1000)).all()
    for row in rows:
        candidates = list(staging_directory.glob(f"{row.id}__*__*.stage"))
        if candidates:
            continue
        target = Path(row.storage_path)
        try:
            if _existing_digest(target, row.source_hash) is not True:
                continue
            ref = _committed_ref(store, row.organization_id, row.owner_user_id, row.source_hash, row.suffix)
            if not ref.exists():
                continue
        except (FileNotFoundError, PermissionError, ValueError):
            continue
        session.delete(row)
    session.commit()
    return counts