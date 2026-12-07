"""Owner-scoped account archive with canonical knowledge and original uploaded bytes."""
from __future__ import annotations

import base64
import enum
import hashlib
import json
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
    "platform_admins",
}
_EXCLUDED_EXACT_FIELDS = {
    "password_hash", "access_token_hash", "refresh_token_hash", "challenge_hash",
    "reset_token_hash", "encrypted_secret", "credential_ciphertext",
}


def _sensitive(name: str) -> bool:
    key = name.lower()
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
                parent_name = fk.column.table.name
                if parent_name in {"users", "organizations"}:
                    continue
                parent_ids = seen.get(parent_name)
                if parent_ids:
                    allowed = [key[0] for key in parent_ids]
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
