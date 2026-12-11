"""Knowledge Object keyword & query workspace (REQ-KW-001..004, ADR-092).
Keywords are knowledge inputs: they drive research tasks (source discovery),
and every created task is traced back to its keyword."""
from __future__ import annotations

import csv
import io
import json
import unicodedata
import uuid
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.ai_center import KEYWORD_KINDS, KnowledgeKeyword
from app.models.enums import ResearchMode
from app.models.knowledge_object import KnowledgeObject
from app.services import research_project_service, research_task_service

MAX_IMPORT_BYTES = 2_000_000
MAX_IMPORT_ROWS = 5000
KEYWORD_COLUMNS = ("keyword", "query", "term", "کلمه کلیدی")


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).strip().lower().split())


def _ko(db: Session, organization_id: UUID, ko_id: UUID) -> KnowledgeObject:
    ko = db.execute(select(KnowledgeObject).where(KnowledgeObject.id == ko_id,
                                                  KnowledgeObject.organization_id == organization_id)).scalar_one_or_none()
    if ko is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge object not found")
    return ko


def _int_or_none(v):  # noqa: ANN001, ANN202
    try:
        return int(str(v).replace(",", "").strip()) if v not in (None, "") else None
    except ValueError:
        return None


def _header_token(value: object) -> str:
    token = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in token).split())


_KEYWORD_HEADERS = {
    "keyword": {"keyword", "keywords", "query", "queries", "term", "search term", "search query",
                "کلمه کلیدی", "کلمات کلیدی", "کلیدواژه", "کلیدواژه ها", "عبارت جستجو"},
    "long_tail": {"long tail", "long tail keyword", "long tail keywords", "longtail",
                  "longtail keyword", "عبارت طولانی", "عبارت های طولانی", "کلیدواژه طولانی",
                  "کلمه کلیدی طولانی", "عبارت کلیدی طولانی"},
}
_KEYWORD_HEADER_LOOKUP = {
    _header_token(alias): kind for kind, aliases in _KEYWORD_HEADERS.items() for alias in aliases
}
_METADATA_HEADERS = {
    "type": {"type", "kind", "keyword type", "نوع", "نوع کلیدواژه"},
    "intent": {"intent", "search intent", "هدف جستجو"},
    "source": {"source", "منبع"}, "volume": {"volume", "search volume", "حجم جستجو"},
    "country": {"country", "کشور"}, "language": {"language", "lang", "زبان"},
    "notes": {"notes", "note", "یادداشت"}, "priority": {"priority", "اولویت"},
}
_METADATA_HEADER_LOOKUP = {
    _header_token(alias): key for key, aliases in _METADATA_HEADERS.items() for alias in aliases
}
MAX_IMPORT_SCAN_ROWS = 50_000


def _table_rows(headers, rows, *, row_numbers, sheet_name=None, has_header=True):
    keyword_columns, metadata_columns = [], []
    if has_header:
        for i, header in enumerate(headers):
            token = _header_token(header)
            if token in _KEYWORD_HEADER_LOOKUP:
                keyword_columns.append((i, _KEYWORD_HEADER_LOOKUP[token]))
            elif token in _METADATA_HEADER_LOOKUP:
                metadata_columns.append((i, _METADATA_HEADER_LOOKUP[token]))
    else:
        keyword_columns = [(0, "keyword")]
    if not keyword_columns:
        return [{"keyword": "", "__source_row": next(iter(row_numbers), None),
                 "__source_sheet": sheet_name,
                 "__source_error": "No keyword or long-tail keyword column was found"}]
    output = []
    for row_number, values in zip(row_numbers, rows):
        values = list(values or ())
        if not any(value is not None and str(value).strip() for value in values):
            output.append({
                "keyword": "",
                "__source_row": row_number,
                "__source_sheet": sheet_name,
                "__source_error": "Empty row has no keyword or long-tail value",
            })
            continue
        metadata = {key: values[i] for i, key in metadata_columns
                    if i < len(values) and values[i] not in (None, "")}
        for i, header in enumerate(headers):
            if i >= len(values) or values[i] in (None, ""):
                continue
            token = _header_token(header)
            if token in _KEYWORD_HEADER_LOOKUP or token in _METADATA_HEADER_LOOKUP:
                continue
            name = str(header).strip()
            if name:
                metadata[name] = values[i]
        for i, kind in keyword_columns:
            value = values[i] if i < len(values) else None
            if value is None or not str(value).strip():
                continue
            record = dict(metadata, keyword=str(value).strip())
            if kind == "long_tail" and not record.get("type"):
                record["type"] = "long_tail"
            record["__source_row"], record["__source_sheet"] = row_number, sheet_name
            output.append(record)
            if len(output) > MAX_IMPORT_ROWS:
                raise HTTPException(status_code=422, detail=f"At most {MAX_IMPORT_ROWS} keyword rows per file")
    return output


def _records_from_dicts(records):
    output = []
    for row_number, record in enumerate(records, start=1):
        if isinstance(record, str):
            record = {"keyword": record}
        if not isinstance(record, dict):
            continue
        headers = list(record)
        mapped = [_KEYWORD_HEADER_LOOKUP.get(_header_token(h))
                  or _METADATA_HEADER_LOOKUP.get(_header_token(h)) for h in headers]
        if any(mapped):
            output.extend(_table_rows(headers, [[record.get(h) for h in headers]], row_numbers=[row_number]))
        else:
            output.append({"keyword": "", "__source_row": row_number,
                           "__source_error": "No keyword or long-tail keyword field was found"})
    return output


def _rows_from_xlsx(data: bytes) -> list[dict]:
    from zipfile import ZipFile
    from openpyxl import load_workbook
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries, names = archive.infolist(), set(archive.namelist())
            expanded_size = sum(item.file_size for item in entries)
            if (len(entries) > 1000 or expanded_size > 50_000_000
                    or any(item.file_size and not item.compress_size for item in entries)
                    or any(item.compress_size and item.file_size / item.compress_size > 1000 for item in entries)
                    or "[Content_Types].xml" not in names or "xl/workbook.xml" not in names):
                raise HTTPException(status_code=422, detail="Workbook structure or expanded size is not supported")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=422, detail="Not a readable .xlsx workbook") from None
    output = []
    try:
        for sheet in workbook.worksheets:
            if _header_token(sheet.title) in {"راهنما", "guide", "instructions", "readme"}:
                continue
            iterator = iter(enumerate(sheet.iter_rows(values_only=True), start=1))
            preview, header_at = [], None
            for n, values in iterator:
                if n > MAX_IMPORT_SCAN_ROWS:
                    raise HTTPException(status_code=422, detail="Workbook sheet exceeds scan limit")
                if values is None or not any(v not in (None, "") for v in values):
                    continue
                preview.append((n, tuple(values)))
                if any(_header_token(v) in _KEYWORD_HEADER_LOOKUP
                       or _header_token(v) in _METADATA_HEADER_LOOKUP for v in values):
                    header_at = len(preview) - 1
                    break
                if len(preview) >= 10:
                    break
            if not preview:
                continue
            if header_at is not None:
                header_row, headers = preview[header_at]
                data_rows = [(n, row) for n, row in preview[header_at + 1:]]
                for n, row in iterator:
                    if n > MAX_IMPORT_SCAN_ROWS:
                        raise HTTPException(status_code=422, detail="Workbook sheet exceeds scan limit")
                    if n > header_row and any(v not in (None, "") for v in (row or ())):
                        data_rows.append((n, row))
                if len(data_rows) > MAX_IMPORT_SCAN_ROWS:
                    raise HTTPException(status_code=422, detail="Workbook sheet exceeds scan limit")
                output.extend(_table_rows(headers, [row for _, row in data_rows],
                                          row_numbers=[n for n, _ in data_rows], sheet_name=sheet.title))
            else:
                data_rows = list(preview)
                for n, row in iterator:
                    if n > MAX_IMPORT_SCAN_ROWS:
                        raise HTTPException(status_code=422, detail="Workbook sheet exceeds scan limit")
                    if any(v not in (None, "") for v in (row or ())):
                        data_rows.append((n, row))
                if len(data_rows) > MAX_IMPORT_SCAN_ROWS:
                    raise HTTPException(status_code=422, detail="Workbook sheet exceeds scan limit")
                if any(len([v for v in row if v not in (None, "")]) > 1 for _, row in data_rows):
                    output.append({"keyword": "", "__source_row": data_rows[0][0],
                                   "__source_sheet": sheet.title,
                                   "__source_error": "Add a recognized keyword or long-tail column header"})
                else:
                    output.extend(_table_rows(["keyword"], [row for _, row in data_rows],
                                              row_numbers=[n for n, _ in data_rows],
                                              sheet_name=sheet.title, has_header=False))
            if len(output) > MAX_IMPORT_ROWS:
                raise HTTPException(status_code=422, detail=f"At most {MAX_IMPORT_ROWS} keyword rows per file")
    finally:
        workbook.close()
    return output


def rows_from_upload(filename: str, data: bytes) -> list[dict]:
    if len(data) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="File larger than 2 MB")
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return _rows_from_xlsx(data)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="File must be UTF-8 text, CSV, JSON or .xlsx") from None
    if name.endswith(".json"):
        try:
            payload = json.loads(text)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid JSON") from None
        if isinstance(payload, list) and all(isinstance(x, (str, dict)) for x in payload):
            return _records_from_dicts(payload[:MAX_IMPORT_ROWS + 1])
        if isinstance(payload, dict):
            records = payload.get("keywords") or payload.get("items") or payload.get("data") or payload.get("terms") or payload.get("queries")
            if isinstance(records, list):
                return _records_from_dicts(records[:MAX_IMPORT_ROWS + 1])
        raise HTTPException(status_code=422, detail="JSON must contain a list of keyword terms")
    if name.endswith(".csv"):
        try:
            parsed = list(csv.reader(io.StringIO(text)))
        except csv.Error:
            raise HTTPException(status_code=422, detail="Invalid CSV") from None
        # Keep explicit comma-delimited blank records so they can be reported by row number;
        # physical blank lines still stay ignored.
        nonempty = [
            (i + 1, row) for i, row in enumerate(parsed)
            if any(v.strip() for v in row) or len(row) > 1
        ]
        if not nonempty:
            return []
        first_num, first = nonempty[0]
        recognized = any(_header_token(v) in _KEYWORD_HEADER_LOOKUP
                         or _header_token(v) in _METADATA_HEADER_LOOKUP for v in first)
        if recognized:
            rows = [(n, row) for n, row in nonempty if n > first_num]
            return _table_rows(first, [row for _, row in rows], row_numbers=[n for n, _ in rows])
        if all(len([v for v in row if v.strip()]) <= 1 for _, row in nonempty):
            return _table_rows(["keyword"], [row for _, row in nonempty],
                               row_numbers=[n for n, _ in nonempty], has_header=False)
        return [{"keyword": "", "__source_row": first_num,
                 "__source_error": "Add a recognized keyword or long-tail column header"}]
    if name.endswith(".txt"):
        lines = [(n, line.strip()) for n, line in enumerate(text.splitlines(), 1) if line.strip()]
        if len(lines) > MAX_IMPORT_ROWS:
            raise HTTPException(status_code=422, detail=f"At most {MAX_IMPORT_ROWS} keyword rows per file")
        return [{"keyword": line, "__source_row": n} for n, line in lines]
    raise HTTPException(status_code=422, detail="Supported formats are .xlsx, .csv, .json and .txt")


def build_import_template() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "کلیدواژه‌ها"
    sheet.append(["کلیدواژه", "عبارت طولانی", "نوع", "هدف جستجو", "حجم جستجو", "کشور", "زبان", "یادداشت", "اولویت"])
    sheet.freeze_panes, sheet.auto_filter.ref = "A2", "A1:I5000"
    for i, width in enumerate([30, 42, 18, 24, 16, 14, 14, 32, 16], start=1):
        sheet.column_dimensions[chr(64 + i)].width = width
    for cell in sheet[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="174A67")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 28
    guide = workbook.create_sheet("راهنما")
    guide.append(["راهنمای ورود کلیدواژه‌ها", "راهنما"])
    guide.append(["هر ردیف می‌تواند کلیدواژه یا عبارت طولانی داشته باشد.", "Each row can contain a keyword or long-tail phrase."])
    guide.append(["پرکردن هر دو ستون مجاز است؛ هر مقدار جداگانه ثبت می‌شود.", "Both columns may be filled; each value is imported separately."])
    guide.append(["تکراری‌ها دوباره ثبت نمی‌شوند و در گزارش می‌آیند.", "Duplicates are skipped and counted in the report."])
    guide.column_dimensions["A"].width, guide.column_dimensions["B"].width = 76, 82
    for cell in guide[1]:
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="174A67")
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def import_rows(db: Session, *, organization_id: UUID, ko_id: UUID, rows: list[dict], source: str,
                batch: str | None = None) -> dict:
    _ko(db, organization_id, ko_id)
    if len(rows) > MAX_IMPORT_ROWS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_IMPORT_ROWS} rows per import")
    batch = batch or uuid.uuid4().hex[:12]
    inserted, duplicates, rejected = 0, 0, []
    for n, row in enumerate(rows, 1):
        rownum, sheet = row.get("__source_row", n), row.get("__source_sheet")
        if row.get("__source_error"):
            rejected.append({"row": rownum, "sheet": sheet, "reason": row["__source_error"]})
            continue
        kw = next((str(row[c]).strip() for c in KEYWORD_COLUMNS if row.get(c) not in (None, "")), "")
        if not kw or len(kw) > 500:
            rejected.append({"row": rownum, "sheet": sheet,
                             "reason": "no keyword/query value" if not kw else "longer than 500 characters"})
            continue
        kind = normalize(str(row.get("type") or row.get("kind") or "primary")).replace(" ", "_").replace("-", "_")
        if kind not in KEYWORD_KINDS:
            rejected.append({"row": rownum, "sheet": sheet, "reason": f"unknown type '{kind}'"})
            continue
        raw = {k: (str(v) if v is not None else None) for k, v in row.items() if not k.startswith("__source_")}
        stmt = insert(KnowledgeKeyword).values(
            id=uuid.uuid4(), organization_id=organization_id, knowledge_object_id=ko_id,
            keyword=kw, normalized=normalize(kw), kind=kind, intent=row.get("intent") or None,
            source=row.get("source") or source, volume=_int_or_none(row.get("volume")),
            country=row.get("country") or None, language=row.get("language") or None,
            notes=row.get("notes") or None, priority=row.get("priority") or None,
            import_batch=batch, raw=raw, research_task_ids=[],
        ).on_conflict_do_nothing(constraint="uq_knowledge_keywords_dedupe").returning(KnowledgeKeyword.id)
        if db.execute(stmt).scalar_one_or_none() is not None:
            inserted += 1
        else:
            duplicates += 1
    db.commit()
    return {"batch": batch, "received": len(rows), "inserted": inserted, "duplicates": duplicates, "rejected": rejected}

def search_new_sources(db: Session, *, organization_id: UUID, ko_id: UUID, keyword_ids: list[UUID],
                       actor_user_id: UUID, research_project_id: UUID | None = None) -> dict:
    """Keyword -> query -> research task (source discovery). Traceability is
    stored on the keyword (research_task_ids). Execution uses the configured
    research provider; with none configured the task reports NOT_CONFIGURED."""
    ko = _ko(db, organization_id, ko_id)
    kws = db.execute(select(KnowledgeKeyword).where(KnowledgeKeyword.organization_id == organization_id,
                                                    KnowledgeKeyword.knowledge_object_id == ko_id,
                                                    KnowledgeKeyword.id.in_(keyword_ids))).scalars().all()
    if len(kws) != len(set(keyword_ids)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Keyword not found")
    if research_project_id is None:
        project = research_project_service.create_research_project(
            db, organization_id=organization_id, name=f"Keyword source discovery: {ko.canonical_name}"[:300],
            objective=f"Find new sources for {ko.canonical_name} from selected keywords.", mode=ResearchMode.USER_DRIVEN,
            knowledge_gap_id=None, actor_user_id=actor_user_id)
        research_project_id = project.id
    else:
        from app.security.chat_ownership import require_chat_project_owner
        require_chat_project_owner(db, organization_id=organization_id,
                                   project_id=research_project_id, user_id=actor_user_id)
        project = research_project_service.get_research_project_or_404(
            db, project_id=research_project_id, organization_id=organization_id)
    created = []
    for kw in kws:
        task = research_task_service.create_research_task(
            db, organization_id=organization_id, research_project_id=research_project_id, task_type="source_discovery",
            query=f"{kw.keyword} {ko.canonical_name}" if normalize(ko.canonical_name) not in kw.normalized else kw.keyword,
            actor_user_id=actor_user_id)
        if project.privacy_state == "shared":
            kw.research_task_ids = list(kw.research_task_ids or []) + [str(task.id)]
        # REQ-KW-004: first link of the canonical traceability chain.
        from app.models.keyword_trace import STAGE_RESEARCH, KeywordTrace
        if project.privacy_state == "shared":
            db.add(KeywordTrace(organization_id=organization_id, keyword_id=kw.id, stage=STAGE_RESEARCH,
                                research_task_id=task.id))
        created.append({"keyword_id": str(kw.id), "research_task_id": str(task.id), "query": task.query})
    db.commit()
    return {"research_project_id": str(research_project_id), "tasks": created}
