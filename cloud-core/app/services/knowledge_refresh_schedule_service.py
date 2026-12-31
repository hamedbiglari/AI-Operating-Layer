"""Durable owner-scoped schedules for repeated web discovery and URL refresh."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeRefreshSchedule,
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.sync_job import SyncJob
from app.services import knowledge_web_search_service as web
from app.services.audit import record_audit_log

UTC = timezone.utc
FREQUENCIES = {"manual", "daily", "weekly", "monthly", "quarterly", "semiannual", "annual", "custom"}
RUN_MODES = {"recheck_urls", "discover", "both"}
STATES = {"active", "paused", "cancelled"}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("The schedule clock must be timezone-aware.")
    return value.astimezone(UTC)


def next_occurrence(
    *, frequency: str, timezone_name: str, local_time: str, now: datetime,
    weekday: int | None = None, day_of_month: int | None = None,
    month_of_year: int | None = None, interval_days: int | None = None,
) -> datetime | None:
    """Return the next UTC occurrence, resolving DST gaps to the next valid minute."""
    if frequency == "manual":
        return None
    if frequency not in FREQUENCIES:
        raise ValueError("Unknown schedule frequency.")
    try:
        zone = ZoneInfo(timezone_name)
        clock = time.fromisoformat(local_time)
        if clock.tzinfo is not None or clock.isoformat(timespec="minutes") != local_time:
            raise ValueError("Local time must use HH:MM without an offset.")
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ValueError("Use a valid IANA timezone and local time.") from None
    now_utc = _as_utc(now)
    local_now = now_utc.astimezone(zone)
    if frequency == "weekly" and (weekday is None or not 0 <= weekday <= 6):
        raise ValueError("Weekly schedules need a weekday from 0 through 6.")
    if frequency in {"monthly", "quarterly", "semiannual", "annual"} and (
        day_of_month is None or not 1 <= day_of_month <= 28
    ):
        raise ValueError("Monthly schedules need a day from 1 through 28.")
    if frequency == "annual" and (month_of_year is None or not 1 <= month_of_year <= 12):
        raise ValueError("Annual schedules need a month from 1 through 12.")
    if frequency == "custom" and (interval_days is None or not 1 <= interval_days <= 3650):
        raise ValueError("Custom schedules need an interval from 1 through 3650 days.")

    def at_local(day: date) -> datetime:
        candidate = datetime.combine(day, clock)
        # Gaps at daylight-saving transitions are moved forward to the first
        # valid local minute. Ambiguous times use fold=0 consistently.
        for minute in range(48 * 60 + 1):
            local = candidate + timedelta(minutes=minute)
            aware = local.replace(tzinfo=zone, fold=0)
            if aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == local:
                return aware.astimezone(UTC)
        raise ValueError("No valid local schedule time within 48 hours of the requested time.")

    today = local_now.date()
    if frequency == "daily":
        candidate = at_local(today)
        while candidate <= now_utc:
            candidate = at_local(today + timedelta(days=1))
            today += timedelta(days=1)
        return candidate
    if frequency == "weekly":
        offset = ((weekday or 0) - today.weekday()) % 7
        day = today + timedelta(days=offset)
        candidate = at_local(day)
        if candidate <= now_utc:
            candidate = at_local(day + timedelta(days=7))
        return candidate
    if frequency == "custom":
        day = today + timedelta(days=int(interval_days or 1))
        candidate = at_local(day)
        while candidate <= now_utc:
            day += timedelta(days=int(interval_days or 1))
            candidate = at_local(day)
        return candidate

    months = {"monthly": 1, "quarterly": 3, "semiannual": 6, "annual": 12}[frequency]
    if frequency == "annual":
        month = month_of_year
    elif frequency == "quarterly":
        month = ((today.month - 1) // 3) * 3 + 1
    elif frequency == "semiannual":
        month = ((today.month - 1) // 6) * 6 + 1
    else:
        month = today.month
    month_index = today.year * 12 + month - 1
    for _ in range(1201):
        year, month0 = divmod(month_index, 12)
        month = month0 + 1
        day = date(year, month, int(day_of_month or 1))
        candidate = at_local(day)
        if candidate > now_utc:
            return candidate
        month_index += months
    raise ValueError("Could not calculate the next schedule occurrence.")


def schedule_view(row: KnowledgeRefreshSchedule | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": str(row.id), "knowledge_object_id": str(row.knowledge_object_id),
        "frequency": row.frequency, "timezone": row.timezone_name, "local_time": row.local_time,
        "weekday": row.weekday, "day_of_month": row.day_of_month, "interval_days": row.interval_days,
        "month_of_year": row.month_of_year,
        "run_mode": row.run_mode, "depth": row.requested_depth, "country": row.country,
        "search_lang": row.search_lang, "status": row.status,
        "auto_process_authorized": row.auto_process_authorized,
        "authorization_expires_at": row.authorization_expires_at,
        "max_sources_per_run": row.max_sources_per_run,
        "max_provider_requests_per_run": row.max_provider_requests_per_run,
        "next_run_at": row.next_run_at, "last_run_at": row.last_run_at,
        "last_run_ids": row.last_run_ids or [], "last_error": row.last_error,
    }


def get_schedule(db: Session, *, organization_id: UUID, user_id: UUID, knowledge_id: UUID):
    return db.execute(select(KnowledgeRefreshSchedule).where(
        KnowledgeRefreshSchedule.organization_id == organization_id,
        KnowledgeRefreshSchedule.owner_user_id == user_id,
        KnowledgeRefreshSchedule.knowledge_object_id == knowledge_id,
    )).scalar_one_or_none()


def save_schedule(
    db: Session, *, organization_id: UUID, user_id: UUID, knowledge: KnowledgeObject,
    values: dict[str, Any], now: datetime | None = None,
) -> KnowledgeRefreshSchedule:
    now = _as_utc(now or datetime.now(UTC))
    if values["frequency"] not in FREQUENCIES or values["run_mode"] not in RUN_MODES:
        raise HTTPException(status_code=422, detail="Choose a supported schedule and run mode.")
    row = db.execute(select(KnowledgeRefreshSchedule).where(
        KnowledgeRefreshSchedule.organization_id == organization_id,
        KnowledgeRefreshSchedule.knowledge_object_id == knowledge.id,
    ).with_for_update()).scalar_one_or_none()
    if row is not None and row.owner_user_id != user_id:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if row is None:
        row = KnowledgeRefreshSchedule(
            organization_id=organization_id, owner_user_id=user_id, knowledge_object_id=knowledge.id,
        )
        db.add(row)
    row.frequency = values["frequency"]
    row.timezone_name = values["timezone"]
    row.local_time = values["local_time"]
    row.weekday = values.get("weekday")
    row.day_of_month = values.get("day_of_month")
    row.month_of_year = values.get("month_of_year")
    row.interval_days = values.get("interval_days")
    row.run_mode = values["run_mode"]
    row.requested_depth = values["depth"]
    row.country = values["country"]
    row.search_lang = values["search_lang"]
    row.status = values["status"]
    row.auto_process_authorized = values["auto_process_authorized"]
    expiry = values.get("authorization_expires_at")
    if row.auto_process_authorized:
        if not isinstance(expiry, datetime) or expiry.tzinfo is None or _as_utc(expiry) <= now:
            raise HTTPException(status_code=422, detail="Automatic processing needs a future, timezone-aware authorization expiry.")
        row.authorization_expires_at = _as_utc(expiry)
    else:
        row.authorization_expires_at = None
    row.max_sources_per_run = values["max_sources_per_run"]
    row.max_provider_requests_per_run = values["max_provider_requests_per_run"]
    if row.status not in STATES:
        raise HTTPException(status_code=422, detail="Choose active, paused or cancelled.")
    if row.status == "active":
        if row.auto_process_authorized and (
            row.authorization_expires_at is None or _as_utc(row.authorization_expires_at) <= _as_utc(now or datetime.now(UTC))
        ):
            raise HTTPException(status_code=422, detail="Automatic processing authorization has expired.")
        try:
            row.next_run_at = next_occurrence(
                frequency=row.frequency, timezone_name=row.timezone_name, local_time=row.local_time,
                now=now, weekday=row.weekday, day_of_month=row.day_of_month, interval_days=row.interval_days,
                month_of_year=row.month_of_year,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    else:
        row.next_run_at = None
    row.last_error = None
    db.flush()
    record_audit_log(
        db, organization_id=organization_id, user_id=user_id,
        action="knowledge_refresh_schedule.saved", resource_type="knowledge_refresh_schedule",
        resource_id=row.id,
        new_value={"frequency": row.frequency, "run_mode": row.run_mode, "status": row.status,
                   "auto_process_authorized": row.auto_process_authorized},
    )
    db.commit()
    db.refresh(row)
    return row


def change_state(db: Session, *, row: KnowledgeRefreshSchedule, state: str, now: datetime | None = None):
    if state not in STATES:
        raise HTTPException(status_code=422, detail="Choose active, paused or cancelled.")
    previous = row.status
    row.status = state
    if state == "active":
        clock = _as_utc(now or datetime.now(UTC))
        if row.auto_process_authorized and (
            row.authorization_expires_at is None or _as_utc(row.authorization_expires_at) <= clock
        ):
            raise HTTPException(status_code=422, detail="Automatic processing authorization has expired.")
        try:
            row.next_run_at = next_occurrence(
                frequency=row.frequency, timezone_name=row.timezone_name, local_time=row.local_time,
                now=clock, weekday=row.weekday,
                day_of_month=row.day_of_month, month_of_year=row.month_of_year,
                interval_days=row.interval_days,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    else:
        row.next_run_at = None
    row.last_error = None
    record_audit_log(
        db, organization_id=row.organization_id, user_id=row.owner_user_id,
        action="knowledge_refresh_schedule.state_changed", resource_type="knowledge_refresh_schedule",
        resource_id=row.id, old_value={"status": previous}, new_value={"status": state},
    )
    db.commit()
    db.refresh(row)
    return row


def _has_active_scheduled_run(db: Session, row: KnowledgeRefreshSchedule) -> bool:
    schedule_id = str(row.id)
    active_run = db.scalar(select(KnowledgeWebSearchRun.id).where(
        KnowledgeWebSearchRun.organization_id == row.organization_id,
        KnowledgeWebSearchRun.owner_user_id == row.owner_user_id,
        KnowledgeWebSearchRun.knowledge_object_id == row.knowledge_object_id,
        KnowledgeWebSearchRun.refresh_options["schedule_id"].as_string() == schedule_id,
        or_(KnowledgeWebSearchRun.status.in_(("queued", "running")),
            KnowledgeWebSearchRun.knowledge_update_status.in_(("queued", "processing"))),
    ).limit(1))
    if active_run:
        return True
    return bool(db.scalar(select(SyncJob.id).join(
        KnowledgeWebSearchResult, KnowledgeWebSearchResult.ingestion_job_id == SyncJob.id,
    ).join(KnowledgeWebSearchRun, KnowledgeWebSearchRun.id == KnowledgeWebSearchResult.run_id).where(
        KnowledgeWebSearchRun.organization_id == row.organization_id,
        KnowledgeWebSearchRun.owner_user_id == row.owner_user_id,
        KnowledgeWebSearchRun.knowledge_object_id == row.knowledge_object_id,
        KnowledgeWebSearchRun.refresh_options["schedule_id"].as_string() == schedule_id,
        SyncJob.status.in_(("queued", "running", "retrying")),
    ).limit(1)))


def process_due_schedules(db: Session, *, now: datetime | None = None, limit: int = 50) -> dict:
    """Create durable due runs under row locks; duplicate beat ticks cannot overlap."""
    now = _as_utc(now or datetime.now(UTC))
    rows = db.scalars(select(KnowledgeRefreshSchedule).where(
        KnowledgeRefreshSchedule.status == "active",
        KnowledgeRefreshSchedule.frequency != "manual",
        KnowledgeRefreshSchedule.next_run_at <= now,
    ).order_by(KnowledgeRefreshSchedule.next_run_at, KnowledgeRefreshSchedule.id)
      .limit(max(1, min(int(limit), 100))).with_for_update(skip_locked=True)).all()
    search_ids: list[str] = []
    refresh_ids: list[str] = []
    deferred = 0
    errors = 0
    for row in rows:
        if row.auto_process_authorized and (
            row.authorization_expires_at is None or _as_utc(row.authorization_expires_at) <= now
        ):
            row.status, row.next_run_at = "paused", None
            row.last_error = "Automatic processing authorization expired; review and save the schedule to resume."
            errors += 1
            continue
        if _has_active_scheduled_run(db, row):
            row.next_run_at = now + timedelta(minutes=15)
            row.last_error = "Previous scheduled run is active; this occurrence was deferred."
            deferred += 1
            continue
        try:
            knowledge = db.execute(select(KnowledgeObject).where(
                KnowledgeObject.id == row.knowledge_object_id,
                KnowledgeObject.organization_id == row.organization_id,
                KnowledgeObject.owner_user_id == row.owner_user_id,
            )).scalar_one_or_none()
            if knowledge is None:
                row.status, row.next_run_at = "paused", None
                row.last_error = "Knowledge ownership changed; schedule paused."
                errors += 1
                continue
            if row.run_mode in ("discover", "both") and db.execute(select(KnowledgeWebSearchCredential.id).where(
                KnowledgeWebSearchCredential.organization_id == row.organization_id,
            )).scalar_one_or_none() is None:
                raise HTTPException(status_code=503, detail="Online source search is not configured.")
            occurrence = row.next_run_at
            made_search_ids: list[str] = []
            made_refresh_ids: list[str] = []
            made_ids: list[str] = []
            options = {"schedule_id": str(row.id), "schedule_occurrence": occurrence.isoformat(),
                       "auto_process_authorized": bool(row.auto_process_authorized)}
            options.update({"max_sources_per_run": row.max_sources_per_run,
                            "max_provider_requests_per_run": row.max_provider_requests_per_run,
                            "authorization_expires_at": row.authorization_expires_at.isoformat()
                            if row.authorization_expires_at else None})
            with db.begin_nested():
                if row.run_mode in ("recheck_urls", "both"):
                    refresh_run = web.refresh_run(
                        db, row.knowledge_object_id, row.owner_user_id, row.organization_id,
                        strict_exhaustive=True, commit=False,
                    )
                    refresh_run.refresh_options = {**(refresh_run.refresh_options or {}), **options}
                    if row.auto_process_authorized and refresh_run.result_count:
                        web.set_selection(
                            db, run=refresh_run, result_ids=[], selected=None, select_all=None,
                            select_top_n=min(row.max_sources_per_run, refresh_run.result_count), commit=False,
                        )
                    made_refresh_ids.append(str(refresh_run.id))
                    made_ids.append(str(refresh_run.id))
                if row.run_mode in ("discover", "both"):
                    search_run = web.create_run(
                        db, organization_id=row.organization_id, owner_user_id=row.owner_user_id,
                        knowledge=knowledge, gap=None, mode="saved_keywords", supplied_queries=[],
                        requested_depth=row.requested_depth, country=row.country, search_lang=row.search_lang,
                        commit=False,
                    )
                    search_run.refresh_options = dict(options)
                    made_search_ids.append(str(search_run.id))
                    made_ids.append(str(search_run.id))
            search_ids.extend(made_search_ids)
            refresh_ids.extend(made_refresh_ids)
            row.last_run_at = now
            row.last_run_ids = made_ids
            row.last_error = None
            row.next_run_at = next_occurrence(
                frequency=row.frequency, timezone_name=row.timezone_name, local_time=row.local_time,
                now=now, weekday=row.weekday, day_of_month=row.day_of_month, interval_days=row.interval_days,
                month_of_year=row.month_of_year,
            )
        except (HTTPException, ValueError) as exc:
            row.last_error = str(getattr(exc, "detail", exc))[:1000]
            try:
                row.next_run_at = next_occurrence(
                    frequency=row.frequency, timezone_name=row.timezone_name, local_time=row.local_time,
                    now=now, weekday=row.weekday, day_of_month=row.day_of_month,
                    month_of_year=row.month_of_year, interval_days=row.interval_days,
                )
            except ValueError:
                row.status, row.next_run_at = "paused", None
            errors += 1
    db.commit()
    return {"search_run_ids": search_ids, "refresh_run_ids": refresh_ids,
            "scheduled_count": len(search_ids) + len(refresh_ids), "deferred_count": deferred,
            "error_count": errors}
