"""Owner-scoped account archive with canonical knowledge and original uploaded bytes."""
from __future__ import annotations

import base64
import enum
import hashlib
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.knowledge_object import KnowledgeObject
from app.models.organization import Organization
from app.models.user import User

_EXCLUDED_TABLES = {
    "auth_sessions", "login_codes", "login_code_throttles", "signup_codes",
    "platform_admins", "password_reset_requests",
    "promotional_budgets", "promotional_postings",
}
_EXCLUDED_EXACT_FIELDS = {
    "password_hash", "access_token_hash", "refresh_token_hash", "challenge_hash",
    "reset_token_hash", "encrypted_secret", "credential_ciphertext",
}


def _sensitive(name: str) -> bool:
    # Nested provider metadata can use camelCase or HTTP header spelling.
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.strip()).lower().replace("-", "_")
    compact = key.replace("_", "")
    if compact in {"authorization", "proxyauthorization", "cookie", "setcookie",
                   "privatekey", "passwordhash", "apikey", "accesstoken", "refreshtoken"}:
        return True
    return (
        key in _EXCLUDED_EXACT_FIELDS
        or key.endswith("_token_hash")
        or key == "token" or key.endswith("_token") or "_token_" in key
        or key.endswith("_secret")
        or key.endswith("_ciphertext")
        or key in {"api_key", "private_key", "password", "credential", "access_token", "refresh_token"}
        or "credential" in key or "api_key" in key or "secret" in key or "encrypted" in key
        or key == "storage_path" or key.endswith("_storage_path")
    )


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, bytes):
        return {"encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (list, tuple)):
        return [_safe(x) for x in value]
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items() if not _sensitive(str(k))}
    return str(value)


def _filtered_row(table, row: dict) -> dict:
    return {col.name: _safe(row[col.name]) for col in table.columns
            if col.name in row and not _sensitive(col.name)}


def _pk(row: dict, table) -> tuple:
    return tuple(row[c.name] for c in table.primary_key.columns)


def build_account_backup(db: Session, user: User, target_file) -> dict:
    """Write one account's rows and original source files; never export sibling-tenant records."""
    import app.models  # noqa: F401 — register every ORM model for the metadata walk
    import zipfile
    from app.models.document import Document
    from app.models.document_artifact import DocumentConversion
    from app.models.source import Source
    from app.services import knowledge_representation

    organization_id = user.organization_id
    mappers = [m for m in Base.registry.mappers if m.local_table.name not in _EXCLUDED_TABLES]
    tables = {m.local_table.name: m.local_table for m in mappers}
    records: dict[str, list[dict]] = {}
    seen: dict[str, set[tuple]] = {}

    def add(table, raw) -> bool:
        name = table.name
        row = dict(raw)
        key = _pk(row, table)
        bucket = seen.setdefault(name, set())
        if key in bucket:
            return False
        bucket.add(key)
        records.setdefault(name, []).append(_filtered_row(table, row))
        return True

    # Include this account and its organization header, omitting password/session material.
    add(tables["users"], db.execute(select(User.__table__).where(
        User.__table__.c.id == user.id,
        User.__table__.c.organization_id == organization_id,
    )).mappings().one())
    add(tables["organizations"], db.execute(select(Organization.__table__).where(
        Organization.__table__.c.id == organization_id,
    )).mappings().one())

    # Start with records that explicitly identify this user as their owner.
    for table in tables.values():
        owner_columns = [table.c[n] for n in ("user_id", "owner_user_id", "requested_by_user_id", "created_by_user_id") if n in table.c]
        if not owner_columns:
            continue
        stmt = select(table).where(or_(*(column == user.id for column in owner_columns)))
        if "organization_id" in table.c:
            stmt = stmt.where(table.c.organization_id == organization_id)
        for raw in db.execute(stmt).mappings():
            add(table, raw)

    # Follow real foreign keys only when every already-included parent reference is in-scope.
    # This avoids pulling sibling users' records through a shared organization or a nullable link.
    changed = True
    while changed:
        changed = False
        for table in tables.values():
            predicates = []
            for fk in table.foreign_keys:
                parent_table = fk.column.table
                parent_name = parent_table.name
                if parent_name in {"users", "organizations"}:
                    continue
                # A ForeignKey can point at a non-primary column, especially as
                # one member of a composite constraint. Match the referenced
                # column's values from already-scoped parent rows instead of
                # assuming every relationship targets the first PK column.
                parent_rows = records.get(parent_name, [])
                if parent_rows:
                    allowed = {
                        row[fk.column.name]
                        for row in parent_rows
                        if fk.column.name in row and row[fk.column.name] is not None
                    }
                    if not allowed:
                        continue
                    predicates.append(fk.parent.in_(allowed))
            if not predicates:
                continue
            stmt = select(table).where(and_(*predicates))
            owner_columns = [table.c[n] for n in ("user_id", "owner_user_id") if n in table.c]
            for column in owner_columns:
                # A child linked to account data but explicitly owned by another user is excluded.
                stmt = stmt.where(column == user.id)
            if "organization_id" in table.c:
                stmt = stmt.where(table.c.organization_id == organization_id)
            for raw in db.execute(stmt).mappings():
                if add(table, raw):
                    changed = True

    # Composite ticket FKs cannot be safely walked by the generic single-column
    # pointer pass above. Include only sent attachments linked to this account's
    # already-scoped tickets; short-lived, unattached uploads are intentionally omitted.
    ticket_ids = [key[0] for key in seen.get("support_tickets", set())]
    attachment_table = tables.get("support_ticket_attachments")
    if ticket_ids and attachment_table is not None:
        stmt = select(attachment_table).where(
            attachment_table.c.organization_id == organization_id,
            attachment_table.c.ticket_id.in_(ticket_ids),
            attachment_table.c.message_id.is_not(None),
        )
        for raw in db.execute(stmt).mappings():
            add(attachment_table, raw)

    counts = {name: len(rows) for name, rows in sorted(records.items())}
    original_files: list[dict] = []
    missing_originals: list[dict] = []
    support_attachment_files: list[dict] = []
    unavailable_support_attachments: list[dict] = []
    document_ids = [key[0] for key in seen.get("documents", set())]
    with zipfile.ZipFile(target_file, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr(
            "README.txt",
            "AI Operating Layer account backup / پشتیبان حساب AI Operating Layer\n"
            "This archive contains account-owned records, original uploaded files when available, "
            "knowledge exports, chat/support history, and sent ticket attachments.\n"
            "Credential secrets and active sessions are excluded. Protect this archive as private data.\n"
            "بایگانی خصوصی حساب شماست؛ آن را محرمانه نگه دارید.\n"
            "Account ID: " + str(user.id) + "\n",
        )
        for name, rows in sorted(records.items()):
            with archive.open("records/" + name + ".jsonl", "w") as out:
                for row in rows:
                    out.write((json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))

        knowledge = db.scalars(select(KnowledgeObject).where(
            KnowledgeObject.organization_id == organization_id,
            KnowledgeObject.owner_user_id == user.id,
        )).all()
        for item in knowledge:
            key = str(item.id)
            md = knowledge_representation.to_markdown(db, knowledge_object_id=item.id, organization_id=organization_id)
            data = knowledge_representation.to_json(db, knowledge_object_id=item.id, organization_id=organization_id)
            ld = knowledge_representation.to_json_ld(db, knowledge_object_id=item.id, organization_id=organization_id)
            if md is not None:
                archive.writestr("knowledge/" + key + ".md", md)
            if data is not None:
                archive.writestr("knowledge/" + key + ".json", json.dumps(data, ensure_ascii=False, indent=2))
            if ld is not None:
                archive.writestr("knowledge/" + key + ".jsonld", json.dumps(ld, ensure_ascii=False, indent=2))

        attachment_rows = records.get("support_ticket_attachments", [])
        if attachment_rows:
            from app.models.support_ticket import SupportTicketAttachment
            from app.services.support_attachment_storage import get_support_attachment_store

            attachment_ids = [UUID(row["id"]) for row in attachment_rows]
            attachments = db.scalars(select(SupportTicketAttachment).where(
                SupportTicketAttachment.id.in_(attachment_ids),
                SupportTicketAttachment.organization_id == organization_id,
                SupportTicketAttachment.message_id.is_not(None),
            ).order_by(SupportTicketAttachment.id)).all()
            attachment_store = get_support_attachment_store()
            for attachment in attachments:
                archive_path = f"support_attachments/{attachment.id}.bin"
                try:
                    payload = attachment_store.get(
                        organization_id=organization_id,
                        owner_user_id=user.id,
                        attachment_id=attachment.id,
                    )
                    if len(payload) != attachment.byte_size or hashlib.sha256(payload).hexdigest() != attachment.sha256:
                        raise ValueError("Attachment integrity check failed.")
                except (FileNotFoundError, PermissionError, ValueError, OSError):
                    unavailable_support_attachments.append({
                        "attachment_id": str(attachment.id),
                        "ticket_id": str(attachment.ticket_id),
                    })
                    continue
                archive.writestr(archive_path, payload)
                support_attachment_files.append({
                    "attachment_id": str(attachment.id),
                    "ticket_id": str(attachment.ticket_id),
                    "message_id": str(attachment.message_id),
                    "original_filename": attachment.filename,
                    "archive_path": archive_path,
                    "sha256": attachment.sha256,
                    "size_bytes": attachment.byte_size,
                })

        if document_ids:
            from app.ingestion.storage import get_store
            rows = db.execute(
                select(Document, Source, DocumentConversion)
                .join(Source, Source.id == Document.source_id)
                .join(DocumentConversion, DocumentConversion.document_id == Document.id)
                .where(
                    Document.organization_id == organization_id,
                    Document.id.in_(document_ids),
                    Source.organization_id == organization_id,
                    Source.owner_user_id == user.id,
                    DocumentConversion.organization_id == organization_id,
                )
                .order_by(Document.id, DocumentConversion.created_at)
            ).all()
            store = get_store()
            for document, source, conversion in rows:
                if not conversion.storage_path:
                    continue
                archive_path = f"originals/{document.id}/{conversion.id}-{conversion.source_hash}"
                try:
                    payload = store.get(
                        organization_id=organization_id,
                        owner_user_id=user.id,
                        storage_path=conversion.storage_path,
                    )
                except (FileNotFoundError, PermissionError, ValueError, OSError):
                    missing_originals.append({"document_id": str(document.id), "conversion_id": str(conversion.id)})
                    continue
                archive.writestr(archive_path, payload)
                original_files.append({
                    "document_id": str(document.id), "source_id": str(source.id),
                    "conversion_id": str(conversion.id), "original_filename": conversion.original_filename,
                    "archive_path": archive_path, "sha256": conversion.source_hash,
                    "size_bytes": len(payload), "mime_type": conversion.source_mime_type,
                })

        manifest = {
            "format": "AIOL-account-backup-v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "scope": "one user; organization-scoped records are included only when owned by or linked to that user",
            "user_id": str(user.id),
            "organization_id": str(organization_id),
            "tables": counts,
            "original_files": original_files,
            "original_files_unavailable": missing_originals,
            "support_attachment_files": support_attachment_files,
            "support_attachments_unavailable": unavailable_support_attachments,
            "sensitive_fields_omitted": sorted(_EXCLUDED_EXACT_FIELDS),
            "restore": "Portable export only; it is not an importable database snapshot.",
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


class BackupRestoreError(ValueError):
    """The uploaded account archive cannot be safely restored."""


_RESTORE_EXCLUDED_TABLES = _EXCLUDED_TABLES | {
    "users", "organizations", "email_outbox", "support_channel_outbox",
    "support_channel_links", "support_channel_link_tokens",
}
_RESTORE_EXCLUDED_PARTS = (
    "auth", "session", "token", "secret", "credential", "outbox", "audit",
    "wallet", "finance", "payment", "billing", "invoice", "coupon", "ledger",
    "payout", "withdraw", "subscription", "transaction", "support_channel",
    "permission", "grant", "share", "email_campaign", "execution",
    "background", "sync_job", "worker", "task", "transfer",
)
_MAX_RESTORE_ARCHIVE_BYTES = 512 * 1024 * 1024
_MAX_RESTORE_TOTAL_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
_MAX_RESTORE_RECORD_FILE_BYTES = 256 * 1024 * 1024
_MAX_RESTORE_FILE_BYTES = 256 * 1024 * 1024
_MAX_RESTORE_ROWS = 100_000


def _restore_table_excluded(name: str, table) -> bool:
    if name in _RESTORE_EXCLUDED_TABLES or any(part in name.lower() for part in _RESTORE_EXCLUDED_PARTS):
        return True
    # Export omits secret fields. Skip tables where that omission would make a
    # required credential or token column impossible to recreate safely.
    return any(
        _sensitive(column.name)
        and not column.nullable
        and column.server_default is None
        and column.default is None
        for column in table.columns
    )


def _restore_text(value: Any) -> str | None:
    return None if value is None else str(value)


def _restore_directly_owned(table, row: dict, user_id: UUID, organization_id: UUID) -> bool:
    if "organization_id" in table.c and _restore_text(row.get("organization_id")) != str(organization_id):
        return False
    owner_columns = [name for name in ("user_id", "owner_user_id") if name in table.c]
    if not owner_columns:
        return False
    values = [_restore_text(row.get(name)) for name in owner_columns]
    return (
        any(value == str(user_id) for value in values)
        and all(value in (None, str(user_id)) for value in values)
    )


def _restore_parent_exists(db: Session, parent_table, remote_values: dict[str, Any],
                           user_id: UUID, organization_id: UUID) -> bool:
    from sqlalchemy import and_, select

    predicates = [
        parent_table.c[name] == _restore_value(parent_table.c[name], value)
        for name, value in remote_values.items()
        if name in parent_table.c and value is not None
    ]
    if len(predicates) != len(remote_values):
        return False
    parent = db.execute(select(parent_table).where(and_(*predicates))).mappings().first()
    if parent is None:
        return False
    if "organization_id" in parent_table.c:
        if _restore_text(parent.get("organization_id")) != str(organization_id):
            return False
    owner_columns = [name for name in ("user_id", "owner_user_id") if name in parent_table.c]
    if owner_columns:
        owners = [_restore_text(parent.get(name)) for name in owner_columns]
        if not any(value == str(user_id) for value in owners):
            return False
        if any(value not in (None, str(user_id)) for value in owners):
            return False
    return True


def _restore_references_safe(db: Session, table, row: dict, *,
                             archive_rows: dict[str, list[dict]],
                             accepted_rows: dict[str, list[dict]],
                             user_id: UUID, organization_id: UUID,
                             require_account_parent: bool) -> tuple[bool, bool]:
    """Validate tenant/account references; return (valid, waiting_for_parent)."""
    linked = False
    candidate_tables = set(archive_rows)
    for constraint in table.foreign_key_constraints:
        elements = list(constraint.elements)
        if not elements:
            continue
        parent_table = elements[0].column.table
        local_values = [(element.parent.name, row.get(element.parent.name),
                         element.column.name) for element in elements]
        # SQL MATCH SIMPLE treats any NULL member of a composite key as no reference.
        if any(value is None for _, value, _ in local_values):
            continue
        remote_values = {remote: value for _, value, remote in local_values}
        parent_name = parent_table.name

        if parent_name == "organizations":
            if any(
                remote == "id" and _restore_text(value) != str(organization_id)
                for remote, value in remote_values.items()
            ):
                return False, False
            if any(
                remote == "organization_id" and _restore_text(value) != str(organization_id)
                for remote, value in remote_values.items()
            ):
                return False, False
            continue

        if parent_name == "users":
            # Never restore a cross-user identity link. Nullable author/creator
            # references to another user are anonymized while preserving content.
            for local, value, remote in local_values:
                if remote == "id" and _restore_text(value) != str(user_id):
                    column = table.c[local]
                    if column.nullable:
                        row[local] = None
                    else:
                        return False, False
                elif remote == "organization_id" and _restore_text(value) != str(organization_id):
                    return False, False
            continue

        accepted_parent = any(
            all(_restore_text(parent.get(remote)) == _restore_text(value)
                for remote, value in remote_values.items())
            for parent in accepted_rows.get(parent_name, [])
        )
        if accepted_parent:
            linked = True
            continue

        archive_parent = any(
            all(_restore_text(parent.get(remote)) == _restore_text(value)
                for remote, value in remote_values.items())
            for parent in archive_rows.get(parent_name, [])
        )
        if archive_parent:
            return False, True

        if not _restore_parent_exists(db, parent_table, remote_values, user_id, organization_id):
            return False, False

    return (linked or not require_account_parent), False


def _restore_value(column, value: Any) -> Any:
    import base64
    import enum
    from datetime import date, datetime
    from decimal import Decimal
    from uuid import UUID as UUIDType

    if value is None:
        return None
    try:
        python_type = column.type.python_type
    except (AttributeError, NotImplementedError):
        return value
    if python_type is UUIDType:
        return value if isinstance(value, UUIDType) else UUIDType(str(value))
    if python_type is datetime and isinstance(value, str):
        return datetime.fromisoformat(value)
    if python_type is date and isinstance(value, str):
        return date.fromisoformat(value)
    if python_type is Decimal and not isinstance(value, Decimal):
        return Decimal(str(value))
    if python_type is bytes and isinstance(value, dict) and value.get("encoding") == "base64":
        return base64.b64decode(value.get("data", ""), validate=True)
    if python_type in (dict, list):
        return _safe(value)
    if isinstance(python_type, type) and issubclass(python_type, enum.Enum):
        return value if isinstance(value, python_type) else python_type(value)
    return value


def restore_account_backup(db: Session, user: User, archive_data: bytes) -> dict[str, Any]:
    """Merge a portable archive into the same existing account, preserving live identity and billing."""
    import hashlib
    import json
    import stat
    import zipfile
    from collections import defaultdict
    from io import BytesIO
    from sqlalchemy import and_, select, update
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from uuid import UUID as UUIDType

    if not archive_data or len(archive_data) > _MAX_RESTORE_ARCHIVE_BYTES:
        raise BackupRestoreError("The ZIP archive is empty or exceeds the 512 MiB limit.")
    import app.models  # noqa: F401 — register every ORM model for the metadata walk

    tables = {mapper.local_table.name: mapper.local_table for mapper in Base.registry.mappers}
    try:
        archive = zipfile.ZipFile(BytesIO(archive_data), "r")
    except (zipfile.BadZipFile, OSError):
        raise BackupRestoreError("The uploaded file is not a valid account backup ZIP.") from None

    with archive:
        infos = archive.infolist()
        names: dict[str, zipfile.ZipInfo] = {}
        total_uncompressed = 0
        for info in infos:
            name = info.filename
            parts = name.replace("\\", "/").split("/")
            if (
                not name or "\\" in info.orig_filename or "\x00" in info.orig_filename or name.startswith("/")
                or any(part in (".", "..") for part in parts)
                or (info.external_attr >> 16) & 0o170000 == stat.S_IFLNK
                or info.flag_bits & 0x1
            ):
                if info.is_dir():
                    continue
                raise BackupRestoreError("The archive contains an unsafe or encrypted path.")
            if info.is_dir():
                continue
            if name in names:
                raise BackupRestoreError("The archive contains duplicate file names.")
            total_uncompressed += info.file_size
            if total_uncompressed > _MAX_RESTORE_TOTAL_UNCOMPRESSED_BYTES:
                raise BackupRestoreError("The archive expands beyond the 2 GiB safety limit.")
            names[name] = info

        manifest_info = names.get("manifest.json")
        if manifest_info is None or manifest_info.file_size > 2 * 1024 * 1024:
            raise BackupRestoreError("The archive manifest is missing or too large.")
        try:
            manifest = json.loads(archive.read(manifest_info).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
            raise BackupRestoreError("The archive manifest is invalid.") from None
        if (
            not isinstance(manifest, dict)
            or manifest.get("format") != "AIOL-account-backup-v1"
            or manifest.get("user_id") != str(user.id)
            or manifest.get("organization_id") != str(user.organization_id)
        ):
            raise BackupRestoreError("Restore requires a backup created for this exact existing account.")

        archive_rows: dict[str, list[dict]] = defaultdict(list)
        row_seen: dict[str, set[tuple]] = defaultdict(set)
        record_count = 0
        for name, info in names.items():
            if not name.startswith("records/") or not name.endswith(".jsonl"):
                continue
            table_name = name[len("records/"):-len(".jsonl")]
            if info.file_size > _MAX_RESTORE_RECORD_FILE_BYTES:
                raise BackupRestoreError("A records file exceeds the 256 MiB limit.")
            table = tables.get(table_name)
            if table is None:
                with archive.open(info, "r") as stream:
                    for raw_line in stream:
                        if raw_line.strip():
                            record_count += 1
                            if record_count > _MAX_RESTORE_ROWS:
                                raise BackupRestoreError("The archive contains too many database records.")
                continue  # Older backups may contain tables removed by a later release.
            with archive.open(info, "r") as stream:
                for raw_line in stream:
                    if not raw_line.strip():
                        continue
                    record_count += 1
                    if record_count > _MAX_RESTORE_ROWS:
                        raise BackupRestoreError("The archive contains too many database records.")
                    try:
                        row = json.loads(raw_line.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        raise BackupRestoreError("A database records file contains invalid JSON.") from None
                    if not isinstance(row, dict):
                        raise BackupRestoreError("A database records file contains a non-object row.")
                    unknown = set(row) - set(table.c.keys())
                    if unknown or any(_sensitive(field) for field in row):
                        raise BackupRestoreError("A database record contains unsupported or sensitive fields.")
                    if any(row.get(col.name) is None for col in table.primary_key.columns):
                        raise BackupRestoreError("A database record is missing its primary key.")
                    key = tuple(_restore_text(row.get(col.name)) for col in table.primary_key.columns)
                    if key in row_seen[table_name]:
                        raise BackupRestoreError("A database records file repeats a primary key.")
                    row_seen[table_name].add(key)
                    archive_rows[table_name].append(row)

        user_rows = archive_rows.get("users", [])
        organization_rows = archive_rows.get("organizations", [])
        if not any(
            _restore_text(row.get("id")) == str(user.id)
            and _restore_text(row.get("organization_id")) == str(user.organization_id)
            for row in user_rows
        ) or not any(
            _restore_text(row.get("id")) == str(user.organization_id)
            for row in organization_rows
        ):
            raise BackupRestoreError("The archive is missing its account identity records.")

        excluded_rows = 0
        candidates: dict[str, list[dict]] = defaultdict(list)
        for table_name, rows in archive_rows.items():
            table = tables[table_name]
            if _restore_table_excluded(table_name, table):
                excluded_rows += len(rows)
                continue
            for row in rows:
                if "organization_id" in table.c and _restore_text(row.get("organization_id")) != str(user.organization_id):
                    excluded_rows += 1
                    continue
                owner_fields = [field for field in ("user_id", "owner_user_id") if field in table.c]
                if owner_fields:
                    if not _restore_directly_owned(table, row, user.id, user.organization_id):
                        excluded_rows += 1
                        continue
                candidates[table_name].append(dict(row))

        # File metadata and bytes are accepted only when they correspond to a
        # restored database row and pass size/hash checks.
        conversion_rows = {
            _restore_text(row.get("id")): row
            for row in candidates.get("document_conversions", [])
        }
        document_rows = {
            _restore_text(row.get("id")): row
            for row in candidates.get("documents", [])
        }
        original_files = manifest.get("original_files") or []
        restored_originals = 0
        source_store = None
        for item in original_files:
            if not isinstance(item, dict):
                raise BackupRestoreError("The archive original-file manifest is invalid.")
            path = item.get("archive_path")
            conversion = conversion_rows.get(str(item.get("conversion_id")))
            document = document_rows.get(str(item.get("document_id")))
            if (
                not isinstance(path, str) or not path.startswith("originals/") or path not in names
                or conversion is None or document is None
                or _restore_text(conversion.get("document_id")) != str(item.get("document_id"))
                or _restore_text(conversion.get("source_hash")) != item.get("sha256")
            ):
                raise BackupRestoreError("An original file does not match its archived document records.")
            info = names[path]
            if info.file_size > _MAX_RESTORE_FILE_BYTES:
                raise BackupRestoreError("An original file exceeds the 256 MiB limit.")
            payload = archive.read(info)
            digest = hashlib.sha256(payload).hexdigest()
            if len(payload) != item.get("size_bytes") or digest != item.get("sha256"):
                raise BackupRestoreError("An original file failed its size or SHA-256 check.")
            if source_store is None:
                from app.ingestion.storage import get_store
                source_store = get_store()
            from app.services.transactional_source_storage import (
                restore_original_source_transactionally,
            )
            from app.services.transaction_journal import get_transaction_journal
            stored = restore_original_source_transactionally(
                source_store,
                organization_id=user.organization_id,
                owner_user_id=user.id,
                data=payload,
                filename=str(item.get("original_filename") or "source"),
                journal=get_transaction_journal(db),
            )
            if stored.source_hash != digest:
                raise BackupRestoreError("An original file failed storage verification.")
            conversion["storage_path"] = stored.storage_path
            if conversion.get("is_current"):
                document["storage_path"] = stored.storage_path
            restored_originals += 1

        attachment_rows = {
            _restore_text(row.get("id")): row
            for row in candidates.get("support_ticket_attachments", [])
        }
        attachment_files = manifest.get("support_attachment_files") or []
        restored_support_attachments = 0
        attachment_store = None
        included_attachment_ids: set[str] = set()
        pending_attachment_files: dict[str, str] = {}
        for item in attachment_files:
            if not isinstance(item, dict):
                raise BackupRestoreError("The support-attachment manifest is invalid.")
            attachment_id = str(item.get("attachment_id") or "")
            row = attachment_rows.get(attachment_id)
            path = item.get("archive_path")
            if (
                not attachment_id or attachment_id in included_attachment_ids
                or not isinstance(path, str) or not path.startswith("support_attachments/") or path not in names or row is None
                or _restore_text(row.get("ticket_id")) != str(item.get("ticket_id"))
                or _restore_text(row.get("message_id")) != str(item.get("message_id"))
                or row.get("sha256") != item.get("sha256")
            ):
                raise BackupRestoreError("A support attachment does not match its archived ticket records.")
            info = names[path]
            if info.file_size > 5 * 1024 * 1024:
                raise BackupRestoreError("A support attachment exceeds the 5 MiB limit.")
            payload = archive.read(info)
            digest = hashlib.sha256(payload).hexdigest()
            if len(payload) != item.get("size_bytes") or len(payload) != row.get("byte_size") or digest != item.get("sha256"):
                raise BackupRestoreError("A support attachment failed its size or SHA-256 check.")
            if attachment_store is None:
                from app.services.support_attachment_storage import get_support_attachment_store
                attachment_store = get_support_attachment_store()
            try:
                existing_bytes = attachment_store.get(
                    organization_id=user.organization_id,
                    owner_user_id=user.id,
                    attachment_id=UUIDType(attachment_id),
                )
            except FileNotFoundError:
                existing_bytes = None
            if existing_bytes is not None and hashlib.sha256(existing_bytes).hexdigest() != digest:
                raise BackupRestoreError("An attachment ID already contains different bytes; no files were overwritten.")
            if existing_bytes is None:
                pending_attachment_files[attachment_id] = path
            included_attachment_ids.add(attachment_id)
            restored_support_attachments += 1

        # Do not recreate attachment metadata without its private file bytes.
        if "support_ticket_attachments" in candidates:
            kept = []
            for row in candidates["support_ticket_attachments"]:
                if _restore_text(row.get("id")) in included_attachment_ids:
                    kept.append(row)
                else:
                    excluded_rows += 1
            candidates["support_ticket_attachments"] = kept

        accepted: dict[str, list[dict]] = defaultdict(list)
        # Directly owned rows form the safe roots of the import graph.
        for table_name, rows in candidates.items():
            table = tables[table_name]
            for row in rows:
                if _restore_directly_owned(table, row, user.id, user.organization_id):
                    accepted[table_name].append(row)

        # Remove directly owned rows whose references escape the account. Then
        # include descendants only when they link to already validated records.
        changed = True
        while changed:
            changed = False
            for table_name in list(accepted):
                table = tables[table_name]
                kept = []
                for row in accepted[table_name]:
                    valid, _ = _restore_references_safe(
                        db, table, row, archive_rows=archive_rows, accepted_rows=accepted,
                        user_id=user.id, organization_id=user.organization_id,
                        require_account_parent=False,
                    )
                    if valid:
                        kept.append(row)
                    else:
                        excluded_rows += 1
                        changed = True
                accepted[table_name] = kept
            for table_name, rows in candidates.items():
                table = tables[table_name]
                for row in rows:
                    if row in accepted.get(table_name, []):
                        continue
                    if _restore_directly_owned(table, row, user.id, user.organization_id):
                        continue
                    valid, waiting = _restore_references_safe(
                        db, table, row, archive_rows=archive_rows, accepted_rows=accepted,
                        user_id=user.id, organization_id=user.organization_id,
                        require_account_parent=True,
                    )
                    if valid:
                        accepted[table_name].append(row)
                        changed = True
                    elif not waiting:
                        excluded_rows += 1
            # Keep each row once even when multiple parent paths identify it.
            for table_name in list(accepted):
                unique = {}
                table = tables[table_name]
                for row in accepted[table_name]:
                    key = tuple(_restore_text(row.get(col.name)) for col in table.primary_key.columns)
                    unique[key] = row
                accepted[table_name] = list(unique.values())

        # Refuse to overwrite any existing row that is not already within this
        # account's data scope.
        for table_name, rows in accepted.items():
            table = tables[table_name]
            for row in rows:
                identity = and_(*(table.c[col.name] == _restore_value(table.c[col.name], row[col.name])
                                  for col in table.primary_key.columns))
                current = db.execute(select(table).where(identity)).mappings().first()
                if current is None:
                    continue
                current_row = dict(current)
                if "organization_id" in table.c and _restore_text(current_row.get("organization_id")) != str(user.organization_id):
                    raise BackupRestoreError("An archive record conflicts with another organization's data.")
                owner_fields = [field for field in ("user_id", "owner_user_id") if field in table.c]
                if owner_fields and not _restore_directly_owned(table, current_row, user.id, user.organization_id):
                    raise BackupRestoreError("An archive record conflicts with another user's data.")
                if not owner_fields:
                    safe, _ = _restore_references_safe(
                        db, table, current_row, archive_rows=archive_rows, accepted_rows=accepted,
                        user_id=user.id, organization_id=user.organization_id,
                        require_account_parent=True,
                    )
                    if not safe:
                        raise BackupRestoreError("An archive record conflicts with data outside this account.")

        # Import tables in foreign-key order. Nullable cycles are temporarily
        # unlinked and restored after all related rows exist.
        dependencies: dict[str, set[str]] = {name: set() for name, rows in accepted.items() if rows}
        for table_name, rows in accepted.items():
            table = tables[table_name]
            for constraint in table.foreign_key_constraints:
                elements = list(constraint.elements)
                if not elements:
                    continue
                parent_name = elements[0].column.table.name
                if (
                    parent_name in dependencies and parent_name != table_name
                    and any(all(row.get(element.parent.name) is not None for element in elements)
                            for row in rows)
                ):
                    dependencies[table_name].add(parent_name)

        deferred: list[tuple[str, tuple, dict[str, Any]]] = []
        # Self-references are restored in a second pass so archives larger than
        # one insert batch do not depend on row ordering.
        for table_name, rows in accepted.items():
            table = tables[table_name]
            for constraint in table.foreign_key_constraints:
                elements = list(constraint.elements)
                if not elements or elements[0].column.table.name != table_name:
                    continue
                nullable_local = [
                    element.parent.name for element in elements
                    if table.c[element.parent.name].nullable
                ]
                if not nullable_local:
                    continue
                for row in rows:
                    original = {name: row.get(name) for name in nullable_local}
                    if any(value is not None for value in original.values()):
                        key = tuple(_restore_text(row.get(col.name)) for col in table.primary_key.columns)
                        deferred.append((table_name, key, original))
                        for name in nullable_local:
                            row[name] = None
        order: list[str] = []
        pending = set(dependencies)
        while pending:
            ready = sorted(name for name in pending if not (dependencies[name] & pending))
            if ready:
                order.extend(ready)
                pending.difference_update(ready)
                continue
            deferred_one = False
            for table_name in sorted(pending):
                table = tables[table_name]
                for constraint in table.foreign_key_constraints:
                    elements = list(constraint.elements)
                    if not elements:
                        continue
                    parent_name = elements[0].column.table.name
                    if parent_name not in pending or parent_name == table_name:
                        continue
                    nullable_local = [
                        element.parent.name for element in elements
                        if table.c[element.parent.name].nullable
                    ]
                    if not nullable_local:
                        continue
                    for row in accepted[table_name]:
                        original = {name: row.get(name) for name in nullable_local}
                        if any(value is not None for value in original.values()):
                            key = tuple(_restore_text(row.get(col.name)) for col in table.primary_key.columns)
                            deferred.append((table_name, key, original))
                            for name in nullable_local:
                                row[name] = None
                    dependencies[table_name].discard(parent_name)
                    deferred_one = True
                    break
                if deferred_one:
                    break
            if not deferred_one:
                raise BackupRestoreError("The archive contains a non-nullable foreign-key cycle that cannot be restored safely.")

        imported = 0
        for table_name in order:
            table = tables[table_name]
            rows = accepted[table_name]
            pk_columns = list(table.primary_key.columns)
            if not pk_columns:
                continue
            converted = [
                {name: _restore_value(table.c[name], value) for name, value in row.items()}
                for row in rows
            ]
            for start in range(0, len(converted), 250):
                batch = converted[start:start + 250]
                statement = pg_insert(table).values(batch)
                pk_names = {column.name for column in pk_columns}
                update_values = {
                    column.name: getattr(statement.excluded, column.name)
                    for column in table.columns
                    if column.name not in pk_names and any(column.name in row for row in batch)
                }
                if update_values:
                    statement = statement.on_conflict_do_update(
                        index_elements=pk_columns,
                        set_=update_values,
                    )
                else:
                    statement = statement.on_conflict_do_nothing(index_elements=pk_columns)
                db.execute(statement)
                imported += len(batch)

        for table_name, key, values in deferred:
            table = tables[table_name]
            converted_key = [
                _restore_value(table.c[col.name], value)
                for col, value in zip(table.primary_key.columns, key)
            ]
            identity = and_(*(col == value for col, value in zip(table.primary_key.columns, converted_key)))
            converted_values = {
                name: _restore_value(table.c[name], value)
                for name, value in values.items()
            }
            db.execute(update(table).where(identity).values(**converted_values))

        db.flush()

        # Only materialize attachments whose database records survived
        # ownership, reference and conflict validation.
        accepted_attachment_ids = {
            str(row["id"])
            for row in accepted.get("support_ticket_attachments", [])
        }
        restored_support_attachments = len(
            included_attachment_ids & accepted_attachment_ids
        )

        for attachment_id, archive_path in pending_attachment_files.items():
            if attachment_id not in accepted_attachment_ids:
                continue

            payload = archive.read(names[archive_path])
            location = {
                "organization_id": user.organization_id,
                "owner_user_id": user.id,
                "attachment_id": UUIDType(attachment_id),
            }

            from app.services.transaction_journal import (
                get_transaction_journal,
            )

            try:
                attachment_store.restore_transactionally(
                    **location,
                    data=payload,
                    journal=get_transaction_journal(db),
                )
            except ValueError as exc:
                raise BackupRestoreError(
                    "An attachment ID already contains different bytes; "
                    "no files were overwritten."
                ) from exc

        excluded_total = max(0, record_count - imported)
        return {
            "strategy": "merge",
            "records_restored": imported,
            "records_skipped": excluded_total,
            "tables_restored": len(order),
            "original_files_restored": restored_originals,
            "support_attachments_restored": restored_support_attachments,
            "billing_and_identity_restored": False,
        }
