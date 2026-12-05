"""Versioned, owner-scoped account snapshots for platform administration.

Backups include the selected account's owned database rows, dependent rows, chat/research/AI job history,
working-memory checkpoints, and retained source files. Authentication material, tenant-wide AI credentials,
billing ledgers, audit logs, and support grants are intentionally never exported or restored.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import tempfile
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, delete, or_, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.types import Date, DateTime, Enum as SAEnum, JSON, LargeBinary, Numeric, Uuid
from sqlalchemy.orm import Session

from app.db.base import Base
from app.ingestion.storage import SAFE_SUFFIXES, get_store
from app.models.user import User

BACKUP_FORMAT = "aiol-account-backup"
BACKUP_VERSION = 1
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_ROWS_JSON_BYTES = 1024 * 1024 * 1024
MAX_ROWS = 250_000
MAX_FILES = 50_000

_EXCLUDED_TABLES = {
    "users", "organizations", "platform_admins", "audit_logs", "archived_audit_logs",
    "support_access_grants", "auth_sessions", "login_codes", "login_code_throttles",
    "password_reset_requests",
    "signup_codes", "email_change_requests", "wallets", "wallet_ledger_entries",
    "wallet_reservations", "payments", "payment_webhook_events",
    "ai_providers", "ai_models", "ai_health_events", "installation_credentials",
    "device_credentials", "device_challenges",
}
_SENSITIVE_COLUMNS = {
    "password_hash", "credential_ciphertext", "access_token", "refresh_token",
    "client_secret", "private_key", "api_key", "secret_key", "password",
}
_BINARY_MARKER = "__aiol_backup_binary_v1__"
_FILE_MARKER = "__aiol_backup_file_v1__"


def _table_allowed(table) -> bool:  # noqa: ANN001
    if table.name in _EXCLUDED_TABLES or not table.primary_key.columns:
        return False
    sensitive = _SENSITIVE_COLUMNS - ({"credential_ciphertext"} if table.name == "ai_provider_accounts" else set())
    return not any(column.name.lower() in sensitive for column in table.columns)


def _pk_key(table, row: dict) -> tuple:  # noqa: ANN001
    return tuple(row[column.name] for column in table.primary_key.columns)


def _row_dict(row) -> dict:  # noqa: ANN001
    return dict(row)


def _owned_query(table, user: User):  # noqa: ANN001
    """Only direct ownership columns can seed account records."""
    predicates = []
    if "owner_user_id" in table.c:
        predicates.append(table.c.owner_user_id == user.id)
    elif "user_id" in table.c:
        predicates.append(table.c.user_id == user.id)
    elif "created_by_user_id" in table.c:
        predicates.append(table.c.created_by_user_id == user.id)
    else:
        return None
    if "organization_id" in table.c:
        predicates.append(table.c.organization_id == user.organization_id)
    return predicates


def _reference_clause(foreign_key, parent_rows: list[dict]):  # noqa: ANN001
    terms = []
    for row in parent_rows:
        terms.append(and_(*(element.parent == row[element.column.name] for element in foreign_key.elements)))
    return or_(*terms) if terms else None


def _collect_rows(db: Session, user: User) -> dict[str, list[dict]]:
    tables = [table for table in Base.metadata.sorted_tables if _table_allowed(table)]
    selected: dict[str, dict[tuple, dict]] = {}
    pending: dict[str, list[dict]] = {}
    selected_count = 0

    def add(table, records, next_pending) -> None:  # noqa: ANN001
        nonlocal selected_count
        if not records:
            return
        bucket = selected.setdefault(table.name, {})
        for record in records:
            row = _row_dict(record)
            key = _pk_key(table, row)
            if key not in bucket:
                bucket[key] = row
                next_pending.setdefault(table.name, []).append(row)
                selected_count += 1
                if selected_count > MAX_ROWS:
                    raise HTTPException(413, "Account backup contains too many database records.")

    for table in tables:
        predicates = _owned_query(table, user)
        if predicates is not None:
            rows = db.execute(select(table).where(*predicates)).mappings().all()
            add(table, rows, pending)

    job_keys = [row["job_key"] for row in selected.get("ai_jobs", {}).values() if row.get("job_key")]
    if job_keys:
        for table_name in ("ai_working_memory", "ai_routing_decisions"):
            table = Base.metadata.tables.get(table_name)
            if table is None or not _table_allowed(table) or "job_key" not in table.c:
                continue
            predicates = [table.c.job_key.in_(job_keys)]
            if "organization_id" in table.c:
                predicates.append(table.c.organization_id == user.organization_id)
            add(table, db.execute(select(table).where(*predicates)).mappings().all(), pending)

    children: dict[str, list[tuple[object, object]]] = {}
    for child in tables:
        for fk in child.foreign_key_constraints:
            parent = fk.referred_table
            if parent.name in _EXCLUDED_TABLES:
                continue
            children.setdefault(parent.name, []).append((child, fk))

    while pending:
        current, pending = pending, {}
        for parent_name, parent_rows in current.items():
            parent_table = Base.metadata.tables.get(parent_name)
            if parent_table is None or parent_name in {"users", "organizations"}:
                continue
            for child, fk in children.get(parent_name, []):
                for start in range(0, len(parent_rows), 250):
                    clause = _reference_clause(fk, parent_rows[start:start + 250])
                    filters = [clause] if clause is not None else []
                    if "organization_id" in child.c:
                        filters.append(child.c.organization_id == user.organization_id)
                    if "owner_user_id" in child.c:
                        filters.append(child.c.owner_user_id == user.id)
                    if "user_id" in child.c:
                        filters.append(child.c.user_id == user.id)
                    rows = db.execute(select(child).where(*filters)).mappings().all()
                    add(child, rows, pending)

    return {name: list(rows.values()) for name, rows in selected.items()}


def _canonical_storage_path(user: User, value: str) -> str:
    store = get_store()
    candidate = Path(value)
    if store.is_user_path(organization_id=user.organization_id, owner_user_id=user.id,
                          storage_path=str(candidate)):
        return str(candidate)
    # Private trash entries are hard links under <account>/trash/<source-id>/<hash>; the canonical
    # content-addressed link remains under <account>/<hash-prefix>/<hash>.
    try:
        if candidate.parent.parent.name == "trash":
            canonical = candidate.parents[2] / candidate.name[:2] / candidate.name
            if store.is_user_path(organization_id=user.organization_id, owner_user_id=user.id,
                                  storage_path=str(canonical)):
                return str(canonical)
    except (IndexError, OSError):
        pass
    raise HTTPException(409, "A stored file is outside the account folder or needs storage migration.")


def _encode_json(value):  # noqa: ANN001, ANN202
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _encode_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode_json(v) for v in value]
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return {_BINARY_MARKER: base64.b64encode(value).decode("ascii")}
    if hasattr(value, "value") and isinstance(value.value, (str, int, float)):
        return value.value
    return value


def _encode_row(table, row: dict, user: User, files: dict[str, bytes]) -> dict:  # noqa: ANN001
    encoded = {}
    store = get_store()
    for column in table.columns:
        if column.computed is not None:
            continue
        value = row.get(column.name)
        if table.name == "ai_provider_accounts":
            # Preserve the user's private account and profile references, never the secret or stale health data.
            redacted = {
                "credential_ciphertext": None, "credential_last4": None,
                "credential_set_at": None, "credential_last_tested_at": None,
                "health_status": "disconnected", "health_checked_at": None,
                "unavailable_until": None, "failure_count": 0, "last_used_at": None,
                "remaining_requests": None, "remaining_tokens": None, "quota_reset_at": None,
            }
            if column.name in redacted:
                value = redacted[column.name]
        if table.name == "ai_executions" and column.name == "wallet_reservation_id":
            # Wallet reservations are intentionally omitted from account backups.
            value = None
        if column.name == "storage_path" and value:
            canonical = _canonical_storage_path(user, str(value))
            try:
                payload = store.get(organization_id=user.organization_id, owner_user_id=user.id,
                                    storage_path=canonical)
            except (FileNotFoundError, PermissionError):
                raise HTTPException(409, "A referenced original is unavailable; account backup was not created.") from None
            digest = hashlib.sha256(payload).hexdigest()
            suffix = Path(canonical).suffix.lower()
            if suffix not in SAFE_SUFFIXES:
                suffix = ""
            archive_name = f"files/{digest}{suffix}"
            files.setdefault(archive_name, payload)
            encoded[column.name] = {_FILE_MARKER: archive_name}
        elif isinstance(column.type, LargeBinary) and value is not None:
            raw = bytes(value) if isinstance(value, memoryview) else value
            encoded[column.name] = {_BINARY_MARKER: base64.b64encode(raw).decode("ascii")}
        else:
            encoded[column.name] = _encode_json(value)
    return encoded


def create_account_backup(db: Session, user: User):
    """Build a signed-by-digest ZIP snapshot in a spooled temp file; never export credentials or auth rows."""
    rows = _collect_rows(db, user)
    files: dict[str, bytes] = {}
    table_names = [table.name for table in Base.metadata.sorted_tables if _table_allowed(table)]
    encoded_rows = {
        name: [_encode_row(Base.metadata.tables[name], row, user, files) for row in rows.get(name, [])]
        for name in table_names
    }
    rows_bytes = json.dumps({"tables": encoded_rows}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if (len(rows_bytes) > MAX_ROWS_JSON_BYTES or len(files) > MAX_FILES or
            sum(len(payload) for payload in files.values()) > MAX_ARCHIVE_BYTES):
        raise HTTPException(413, "Account backup exceeds configured size or file-count limits.")

    manifest = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "organization_id": str(user.organization_id),
        "user_id": str(user.id),
        "user_email": user.email,
        "user_name": user.name,
        "row_count": sum(len(values) for values in encoded_rows.values()),
        "tables": {name: len(values) for name, values in encoded_rows.items()},
        "rows_sha256": hashlib.sha256(rows_bytes).hexdigest(),
        "files": {
            name: {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}
            for name, payload in sorted(files.items())
        },
    }
    archive = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    try:
        with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            bundle.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))
            bundle.writestr("rows.json", rows_bytes)
            for name, payload in files.items():
                bundle.writestr(name, payload)
        archive.seek(0, 2)
        if archive.tell() > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "Account backup exceeds the maximum archive size.")
        archive.seek(0)
        return archive, manifest
    except Exception:
        archive.close()
        raise


def _safe_zip_names(bundle: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    entries = bundle.infolist()
    if len(entries) > MAX_FILES + 2:
        raise HTTPException(413, "Backup archive contains too many files.")
    result = {}
    total = 0
    for entry in entries:
        name = entry.filename
        parts = Path(name).parts
        if (not name or name.startswith("/") or "\\" in name or ".." in parts or
                name in result or entry.is_dir()):
            raise HTTPException(422, "Backup archive contains an unsafe or duplicate path.")
        total += entry.file_size
        if total > MAX_ARCHIVE_BYTES:
            raise HTTPException(413, "Backup archive is too large.")
        if name not in ("manifest.json", "rows.json") and not name.startswith("files/"):
            raise HTTPException(422, "Backup archive contains an unsupported entry.")
        result[name] = entry
    if "manifest.json" not in result or "rows.json" not in result:
        raise HTTPException(422, "Backup archive is missing its manifest or records.")
    return result


def _decode_json(value):  # noqa: ANN001, ANN202
    if isinstance(value, list):
        return [_decode_json(item) for item in value]
    if isinstance(value, dict):
        if set(value) == {_BINARY_MARKER}:
            return base64.b64decode(value[_BINARY_MARKER], validate=True)
        return {key: _decode_json(item) for key, item in value.items()}
    return value


def _decode_column(value, column, files: dict[str, str]):  # noqa: ANN001
    if value is None:
        return None
    if isinstance(value, dict) and set(value) == {_FILE_MARKER}:
        archive_name = value[_FILE_MARKER]
        if archive_name not in files:
            raise HTTPException(422, "Backup record references a missing stored file.")
        return files[archive_name]
    if isinstance(value, dict) and set(value) == {_BINARY_MARKER}:
        return base64.b64decode(value[_BINARY_MARKER], validate=True)
    if isinstance(column.type, Uuid):
        try:
            return UUID(str(value))
        except ValueError:
            raise HTTPException(422, "Backup contains an invalid UUID.") from None
    if isinstance(column.type, DateTime):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise HTTPException(422, "Backup contains an invalid timestamp.") from None
    if isinstance(column.type, Date):
        try:
            return date.fromisoformat(value)
        except (ValueError, TypeError):
            raise HTTPException(422, "Backup contains an invalid date.") from None
    if isinstance(column.type, Numeric):
        return Decimal(str(value))
    if isinstance(column.type, SAEnum) and column.type.enum_class:
        try:
            return column.type.enum_class(value)
        except ValueError:
            raise HTTPException(422, "Backup contains an invalid enum value.") from None
    if isinstance(column.type, JSON):
        return _decode_json(value)
    if isinstance(column.type, LargeBinary):
        return base64.b64decode(value[_BINARY_MARKER], validate=True) if isinstance(value, dict) else value
    return _decode_json(value)



def _purge_unreferenced_storage(db: Session, user: User, paths: set[str]) -> None:
    """Remove only content-addressed files with no remaining database reference for this account."""
    store = get_store()
    for raw_value in paths:
        try:
            canonical = _canonical_storage_path(user, raw_value)
        except HTTPException:
            continue
        referenced = False
        for table in Base.metadata.tables.values():
            if "storage_path" not in table.c:
                continue
            if db.execute(select(table.c.storage_path).where(
                table.c.storage_path.in_({raw_value, canonical})).limit(1)).first():
                referenced = True
                break
        if referenced:
            continue
        canonical_path = Path(canonical)
        if store.is_user_path(organization_id=user.organization_id, owner_user_id=user.id,
                              storage_path=canonical):
            canonical_path.unlink(missing_ok=True)
        raw_path = Path(raw_value)
        if raw_path != canonical_path and raw_path.parent.parent.name == "trash":
            source_id = raw_path.parent.name
            expected = canonical_path.parents[1] / "trash" / source_id / canonical_path.name
            try:
                if raw_path.resolve() == expected.resolve():
                    raw_path.unlink(missing_ok=True)
            except (OSError, IndexError):
                continue


def restore_account_backup(db: Session, user: User, uploaded: BinaryIO, *, mode: str = "merge") -> dict:
    """Validate and restore a snapshot into its original account using merge or exact replace semantics."""
    if mode not in ("merge", "replace"):
        raise HTTPException(422, "Restore mode must be merge or replace.")
    try:
        uploaded.seek(0, 2)
        compressed_size = uploaded.tell()
        uploaded.seek(0)
    except (AttributeError, OSError):
        raise HTTPException(400, "Backup upload is not seekable.") from None
    if compressed_size > MAX_ARCHIVE_BYTES:
        raise HTTPException(413, "Backup archive is too large.")

    created_paths: list[Path] = []
    try:
        with zipfile.ZipFile(uploaded, mode="r") as bundle:
            entries = _safe_zip_names(bundle)
            if entries["manifest.json"].file_size > 1024 * 1024 or entries["rows.json"].file_size > MAX_ROWS_JSON_BYTES:
                raise HTTPException(413, "Backup manifest or records exceed the maximum size.")
            try:
                manifest = json.loads(bundle.read(entries["manifest.json"]))
                rows_payload = bundle.read(entries["rows.json"])
            except (KeyError, json.JSONDecodeError, OSError, zipfile.BadZipFile):
                raise HTTPException(422, "Backup manifest or records are invalid.") from None
            if not isinstance(manifest, dict):
                raise HTTPException(422, "Backup manifest is invalid.")
            if manifest.get("format") != BACKUP_FORMAT or manifest.get("version") != BACKUP_VERSION:
                raise HTTPException(422, "Backup format or version is unsupported.")
            if manifest.get("user_id") != str(user.id) or manifest.get("organization_id") != str(user.organization_id):
                raise HTTPException(409, "This backup belongs to a different account or organization.")
            if len(rows_payload) > MAX_ROWS_JSON_BYTES:
                raise HTTPException(413, "Backup records exceed the maximum size.")
            if hashlib.sha256(rows_payload).hexdigest() != manifest.get("rows_sha256"):
                raise HTTPException(422, "Backup records failed their integrity check.")
            file_manifest = manifest.get("files")
            if not isinstance(file_manifest, dict) or set(file_manifest) != {
                name for name in entries if name.startswith("files/")
            }:
                raise HTTPException(422, "Backup file manifest does not match the archive.")
            file_paths: dict[str, str] = {}
            store = get_store()
            for name, metadata in file_manifest.items():
                if not isinstance(metadata, dict):
                    raise HTTPException(422, "Backup file metadata is invalid.")
                payload = bundle.read(entries[name])
                if (len(payload) != metadata.get("size") or
                        hashlib.sha256(payload).hexdigest() != metadata.get("sha256")):
                    raise HTTPException(422, "A backup file failed its integrity check.")
                stored = store.put(organization_id=user.organization_id, owner_user_id=user.id,
                                   owner_username=user.email, data=payload, filename=Path(name).name)
                if stored.source_hash != metadata.get("sha256"):
                    raise HTTPException(422, "Restored file hash does not match the backup.")
                file_paths[name] = stored.storage_path
                if not stored.deduplicated:
                    created_paths.append(Path(stored.storage_path))

            try:
                body = json.loads(rows_payload)
            except json.JSONDecodeError:
                raise HTTPException(422, "Backup records are not valid JSON.") from None
            table_rows = body.get("tables")
            if not isinstance(table_rows, dict):
                raise HTTPException(422, "Backup records are missing table data.")
            total_rows = sum(len(values) for values in table_rows.values() if isinstance(values, list))
            if total_rows > MAX_ROWS or total_rows != manifest.get("row_count"):
                raise HTTPException(422, "Backup row counts are invalid.")
            allowed_names = {table.name for table in Base.metadata.sorted_tables if _table_allowed(table)}
            manifest_tables = manifest.get("tables")
            if not isinstance(manifest_tables, dict) or set(manifest_tables) != set(table_rows):
                raise HTTPException(422, "Backup table inventory does not match its manifest.")
            if mode == "replace" and set(table_rows) != allowed_names:
                raise HTTPException(422, "Exact replace requires a full account snapshot from this schema version.")
            for table_name, values in table_rows.items():
                if table_name not in allowed_names or not isinstance(values, list):
                    raise HTTPException(422, "Backup references an unsupported data table.")
                table = Base.metadata.tables[table_name]
                if len(values) != manifest.get("tables", {}).get(table_name):
                    raise HTTPException(422, "Backup table counts do not match the manifest.")
                for row in values:
                    if not isinstance(row, dict) or any(key not in table.c for key in row):
                        raise HTTPException(422, "Backup contains an invalid database record.")
                    if any(column.name not in row for column in table.primary_key.columns):
                        raise HTTPException(422, "Backup record is missing its primary key.")
                    if row.get("organization_id") not in (None, str(user.organization_id)):
                        raise HTTPException(409, "Backup contains data from another organization.")
                    for owner_col in ("owner_user_id", "user_id", "created_by_user_id"):
                        if row.get(owner_col) not in (None, str(user.id)):
                            raise HTTPException(409, "Backup contains data owned by another user.")

            decoded: dict[str, list[dict]] = {}
            for table_name, values in table_rows.items():
                table = Base.metadata.tables[table_name]
                decoded[table_name] = [
                    {column.name: _decode_column(row[column.name], column, file_paths)
                     for column in table.columns if column.computed is None and column.name in row}
                    for row in values
                ]

            rows_removed = 0
            deleted_storage_paths: set[str] = set()
            if mode == "replace":
                current = _collect_rows(db, user)
                candidates: dict[str, dict[tuple, dict]] = {}
                archived_keys = {name: {_pk_key(Base.metadata.tables[name], row) for row in values}
                                 for name, values in decoded.items()}
                for table_name, current_records in current.items():
                    table = Base.metadata.tables[table_name]
                    keep = archived_keys.get(table_name, set())
                    removed = {_pk_key(table, row): row for row in current_records if _pk_key(table, row) not in keep}
                    if removed:
                        candidates[table_name] = removed

                # Never remove a snapshot row that an account outside this restore still references.
                all_tables = list(Base.metadata.tables.values())
                candidate_keys = {name: set(records) for name, records in candidates.items()}
                for parent_name, records in candidates.items():
                    for child in all_tables:
                        for fk in child.foreign_key_constraints:
                            if fk.referred_table.name != parent_name:
                                continue
                            for row in records.values():
                                refs = db.execute(select(child).where(_reference_clause(fk, [row]))).mappings().all()
                                for ref in refs:
                                    if _pk_key(child, _row_dict(ref)) not in candidate_keys.get(child.name, set()):
                                        raise HTTPException(409, "Replace is blocked because data outside this account references a record to remove.")

                for table_name, records in candidates.items():
                    table = Base.metadata.tables[table_name]
                    if "storage_path" in table.c:
                        deleted_storage_paths.update(str(row["storage_path"]) for row in records.values()
                                                     if row.get("storage_path"))
                for table in reversed(Base.metadata.sorted_tables):
                    records = candidates.get(table.name)
                    if not records:
                        continue
                    keys = list(records)
                    pk_columns = list(table.primary_key.columns)
                    for start in range(0, len(keys), 500):
                        batch = keys[start:start + 500]
                        condition = (pk_columns[0].in_([key[0] for key in batch]) if len(pk_columns) == 1
                                     else tuple_(*pk_columns).in_(batch))
                        result = db.execute(delete(table).where(condition))
                        rows_removed += max(0, result.rowcount or 0)

            ordered = [table for table in Base.metadata.sorted_tables if table.name in decoded]
            for table in ordered:
                pk_columns = list(table.primary_key.columns)
                lease_columns = {name for name in ("lease_owner", "lease_expires_at") if name in table.c}
                for row in decoded[table.name]:
                    if not all(column.name in row for column in pk_columns):
                        raise HTTPException(422, "Backup record is missing its primary key.")
                    # A backup is account data, not a live worker claim. Clear stale claims on inserts;
                    # on merge, preserve any lease already held by the target worker.
                    row_to_restore = dict(row)
                    for name in lease_columns:
                        row_to_restore[name] = None
                    statement = pg_insert(table).values(**row_to_restore)
                    update_values = {
                        column.name: getattr(statement.excluded, column.name)
                        for column in table.columns
                        if column.name in row and column.name not in lease_columns
                        and column not in pk_columns and column.computed is None
                    }
                    if update_values:
                        statement = statement.on_conflict_do_update(
                            index_elements=pk_columns, set_=update_values)
                    else:
                        statement = statement.on_conflict_do_nothing(index_elements=pk_columns)
                    db.execute(statement)
            db.commit()
            if mode == "replace":
                _purge_unreferenced_storage(db, user, deleted_storage_paths)
            return {"user_id": str(user.id), "organization_id": str(user.organization_id),
                    "rows_restored": total_rows, "rows_removed": rows_removed,
                    "tables_restored": len(decoded), "files_restored": len(file_paths), "mode": mode}
    except HTTPException:
        db.rollback()
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError, ValueError, TypeError) as exc:
        db.rollback()
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise HTTPException(422, f"Backup could not be restored: {type(exc).__name__}.") from None
    except IntegrityError:
        db.rollback()
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise HTTPException(409, "Restore conflicts with a record outside this account or a database constraint.") from None
    except Exception:
        db.rollback()
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise
