"""Online web source discovery for existing knowledge and unresolved gaps."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.integrations.web_search.brave import BraveSearchError, BraveSearchProvider
from app.models.enums import ADMIN_ROLES, KNOWLEDGE_EDITOR_ROLES
from app.models.knowledge_web_search import KnowledgeWebSearchRun
from app.models.user import User
from app.security.dependencies import get_current_user, require_roles
from app.services import (
    knowledge_gap_service, knowledge_service, knowledge_refresh_schedule_service as schedule_svc,
    knowledge_web_search_service as svc,
)
from app.services.audit import record_audit_log


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/knowledge-web-search", tags=["knowledge-web-search"])
Admin = Depends(require_roles(*ADMIN_ROLES))
Editor = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES))


class CredentialIn(BaseModel):
    secret: str = Field(min_length=8, max_length=4096)


class SearchRunIn(BaseModel):
    scholarly_federation: bool = False
    query_expansion_limit: int = Field(default=0, ge=0, le=20)
    knowledge_object_id: UUID
    gap_id: UUID | None = None
    mode: Literal["saved_keywords", "manual_update", "gap_auto", "gap_manual"]
    queries: list[str] = Field(default_factory=list, max_length=250)
    depth: int = Field(default=20, ge=1, le=50000)
    country: str = Field(default="US", min_length=2, max_length=3, pattern=r"^(?:[A-Za-z]{2}|ALL)$")
    search_lang: str = Field(default="en", min_length=2, max_length=12, pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z]{2})?$")


class ResultSelectionIn(BaseModel):
    result_ids: list[UUID] = Field(default_factory=list, max_length=500)
    selected: bool | None = None
    select_all: bool | None = None
    select_top_n: int | None = Field(default=None, ge=1, strict=True)


class RefreshRunIn(BaseModel):
    strict_exhaustive: bool = True


class RefreshScheduleIn(BaseModel):
    frequency: Literal["manual", "daily", "weekly", "monthly", "quarterly", "semiannual", "annual", "custom"]
    timezone: str = Field(default="UTC", min_length=1, max_length=80)
    local_time: str = Field(default="03:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    weekday: int | None = Field(default=0, ge=0, le=6)
    day_of_month: int | None = Field(default=1, ge=1, le=28)
    month_of_year: int | None = Field(default=1, ge=1, le=12)
    interval_days: int | None = Field(default=7, ge=1, le=3650)
    run_mode: Literal["recheck_urls", "discover", "both"] = "both"
    depth: int = Field(default=20, ge=1, le=50000)
    country: str = Field(default="US", min_length=2, max_length=3, pattern=r"^(?:[A-Za-z]{2}|ALL)$")
    search_lang: str = Field(default="en", min_length=2, max_length=12, pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z]{2})?$")
    status: Literal["active", "paused", "cancelled"] = "active"
    auto_process_authorized: bool = False
    authorization_expires_at: datetime | None = None
    max_sources_per_run: int = Field(default=100, ge=1, le=50000)
    max_provider_requests_per_run: int = Field(default=100, ge=1, le=10000)


def _run_view(run: KnowledgeWebSearchRun) -> dict:
    return {
        "id": str(run.id),
        "knowledge_object_id": str(run.knowledge_object_id),
        "gap_id": str(run.gap_id) if run.gap_id else None,
        "mode": run.mode,
        "provider": run.provider,
        "status": run.status,
        "queries": run.queries or [],
        "depth": run.requested_depth,
        "country": run.country,
        "search_lang": run.search_lang,
        "refresh_options": run.refresh_options or {},
        "discovery_metadata": run.discovery_metadata or {},
        "result_count": run.result_count,
        "new_result_count": run.new_result_count,
        "previously_seen_count": run.previously_seen_count,
        "changed_result_count": run.changed_result_count,
        "already_saved_count": run.already_saved_count,
        "error_kind": run.error_kind,
        "error_message": run.error_message,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "completed_at": run.completed_at,
        "knowledge_update_job_id": str(run.knowledge_update_job_id) if run.knowledge_update_job_id else None,
        "knowledge_update_status": run.knowledge_update_status,
        "knowledge_version_id": str(run.knowledge_version_id) if run.knowledge_version_id else None,
    }


def _result_view(result) -> dict:
    return {
        "id": str(result.id),
        "url": result.url,
        "domain": result.domain,
        "title": result.title,
        "snippet": result.snippet,
        "page_age": result.page_age,
        "position": result.position,
        "matched_queries": result.matched_queries or [],
        "comparison_state": result.comparison_state,
        "selected": result.selected,
        "import_status": result.import_status,
        "import_error": result.import_error,
        "source_id": str(result.source_id) if result.source_id else None,
        "ingestion_job_id": str(result.ingestion_job_id) if result.ingestion_job_id else None,
    }


@router.get("/provider")
def provider_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return svc.credential_status(
        db, organization_id=user.organization_id, can_configure=user.role in ADMIN_ROLES,
    )


@router.put("/provider/credential")
def set_provider_credential(body: CredentialIn, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    return svc.save_credential(
        db, organization_id=user.organization_id, actor_user_id=user.id, secret=body.secret,
    )


@router.delete("/provider/credential", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider_credential(user: User = Admin, db: Session = Depends(get_db)) -> None:
    svc.delete_credential(db, organization_id=user.organization_id, actor_user_id=user.id)


@router.post("/provider/test")
def test_provider_credential(user: User = Admin, db: Session = Depends(get_db)) -> dict:
    key = svc._decrypt_provider_key(db, user.organization_id)
    try:
        page = BraveSearchProvider(key).search(
            query="AIOL search connection check", country="US", search_lang="en", count=1, offset=0,
        )
    except BraveSearchError as exc:
        return {"status": "failed", "reason": exc.kind, "message": str(exc)}
    record_audit_log(
        db,
        organization_id=user.organization_id,
        user_id=user.id,
        action="knowledge_web_search.credential_tested",
        resource_type="knowledge_web_search_credential",
        resource_id=None,
        new_value={"provider": "brave", "result_count": len(page.items)},
    )
    db.commit()
    return {"status": "connected", "sample_result_count": len(page.items)}


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def create_search_run(body: SearchRunIn, user: User = Editor, db: Session = Depends(get_db)) -> dict:
    knowledge = knowledge_service.get_knowledge_object_or_404(
        db,
        object_id=body.knowledge_object_id,
        organization_id=user.organization_id,
        user_id=user.id,
    )
    gap = None
    if body.gap_id is not None:
        gap = knowledge_gap_service.get_knowledge_gap_or_404(
            db, gap_id=body.gap_id, organization_id=user.organization_id, user_id=user.id,
        )
        if gap.knowledge_object_id != knowledge.id:
            raise HTTPException(status_code=404, detail="Knowledge gap not found")
    if body.mode in ("gap_auto", "gap_manual") and gap is None:
        raise HTTPException(status_code=422, detail="Gap searches must specify a gap")
    if body.mode in ("saved_keywords", "manual_update") and gap is not None:
        raise HTTPException(status_code=422, detail="Knowledge update searches cannot be attached to a gap")
    if body.mode in ("manual_update", "gap_manual") and not body.queries:
        raise HTTPException(status_code=422, detail="Enter at least one search query")

    run = svc.create_run(
        db,
        organization_id=user.organization_id,
        owner_user_id=user.id,
        knowledge=knowledge,
        gap=gap,
        mode=body.mode,
        supplied_queries=body.queries,
        requested_depth=body.depth,
        scholarly_federation=body.scholarly_federation,
        query_expansion_limit=body.query_expansion_limit,
        country=body.country.upper(),
        search_lang=body.search_lang.lower(),
    )
    from app.workers.tasks import execute_knowledge_web_search
    try:
        execute_knowledge_web_search.delay(str(run.id))
    except Exception as exc:
        logger.warning("web search enqueue failed for run %s: %s", run.id, type(exc).__name__)
        run.status = "failed"
        run.error_kind = "queue_unavailable"
        run.error_message = "The search task could not be queued. No online results were retrieved."
        db.commit()
        db.refresh(run)
    return _run_view(run)


@router.get("/runs")
def list_search_runs(
    knowledge_object_id: UUID,
    gap_id: UUID | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_object_id, organization_id=user.organization_id, user_id=user.id,
    )
    page = svc.list_runs(
        db, organization_id=user.organization_id, user_id=user.id,
        knowledge_object_id=knowledge_object_id, gap_id=gap_id, limit=limit, offset=offset,
    )
    return {**page, "items": [_run_view(row) for row in page["items"]]}


@router.post("/refresh/{knowledge_id}")
def prepare_refresh(knowledge_id: UUID, body: RefreshRunIn | None = Body(default=None),
                    user: User = Editor, db: Session = Depends(get_db)) -> dict:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=user.organization_id, user_id=user.id)
    return _run_view(svc.refresh_run(db, knowledge_id, user.id, user.organization_id,
                                    strict_exhaustive=body.strict_exhaustive if body else True))


@router.get("/schedules/{knowledge_id}")
def get_refresh_schedule(knowledge_id: UUID, user: User = Depends(get_current_user),
                         db: Session = Depends(get_db)) -> dict | None:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=user.organization_id, user_id=user.id,
    )
    row = schedule_svc.get_schedule(
        db, organization_id=user.organization_id, user_id=user.id, knowledge_id=knowledge_id,
    )
    return schedule_svc.schedule_view(row)


@router.put("/schedules/{knowledge_id}")
def put_refresh_schedule(knowledge_id: UUID, body: RefreshScheduleIn,
                         user: User = Editor, db: Session = Depends(get_db)) -> dict:
    knowledge = knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=user.organization_id, user_id=user.id,
    )
    row = schedule_svc.save_schedule(
        db, organization_id=user.organization_id, user_id=user.id, knowledge=knowledge,
        values={**body.model_dump(), "country": body.country.upper(), "search_lang": body.search_lang.lower()},
    )
    return schedule_svc.schedule_view(row)


@router.post("/schedules/{knowledge_id}/{action}")
def change_refresh_schedule(knowledge_id: UUID, action: Literal["pause", "resume", "cancel"],
                            user: User = Editor, db: Session = Depends(get_db)) -> dict:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=knowledge_id, organization_id=user.organization_id, user_id=user.id,
    )
    row = schedule_svc.get_schedule(
        db, organization_id=user.organization_id, user_id=user.id, knowledge_id=knowledge_id,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Refresh schedule not found")
    state = {"pause": "paused", "resume": "active", "cancel": "cancelled"}[action]
    return schedule_svc.schedule_view(schedule_svc.change_state(db, row=row, state=state))


@router.get("/runs/{run_id}")
def get_search_run(run_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return _run_view(svc.get_run(db, run_id=run_id, organization_id=user.organization_id, user_id=user.id))


def _page_view(db, run, page):
    page = {**page, "refresh_counts": svc.refresh.summary(db, run)}
    checks = svc.refresh.outcomes(db, run, page["items"]) if run.provider == svc.refresh.PROVIDER else {}
    return {**page, "items": [
        {**_result_view(row),
         "content_check": checks.get(row.ingestion_job_id, (None, None, None))[1],
         "content_comparison": checks.get(row.ingestion_job_id, (None, None, None))[2]}
        for row in page["items"]
    ]}


@router.get("/runs/{run_id}/results")
def list_search_results(
    run_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    run = svc.get_run(db, run_id=run_id, organization_id=user.organization_id, user_id=user.id)
    page = svc.list_results(db, run=run, limit=limit, offset=offset)
    return _page_view(db, run, page)


@router.patch("/runs/{run_id}/selection")
def update_result_selection(
    run_id: UUID,
    body: ResultSelectionIn,
    user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    run = svc.get_run(db, run_id=run_id, organization_id=user.organization_id, user_id=user.id)
    selection_modes = sum((bool(body.result_ids), body.select_all is not None, body.select_top_n is not None))
    if selection_modes != 1:
        raise HTTPException(status_code=422, detail="Choose result IDs, select_all, or select_top_n")
    page = svc.set_selection(
        db, run=run, result_ids=body.result_ids, selected=body.selected,
        select_all=body.select_all, select_top_n=body.select_top_n,
    )
    return _page_view(db, run, page)


@router.post("/runs/{run_id}/import", status_code=status.HTTP_202_ACCEPTED)
def import_selected_results(
    run_id: UUID,
    user: User = Editor,
    db: Session = Depends(get_db),
) -> dict:
    run = svc.get_run(db, run_id=run_id, organization_id=user.organization_id, user_id=user.id)
    outcome = svc.import_selected(db, run=run, actor_user_id=user.id)
    if outcome.get("items"):
        from app.workers.tasks import ingest_document_job
        dispatch_errors = []
        for item in outcome["items"]:
            try:
                ingest_document_job.delay(item["job_id"])
            except Exception as exc:
                logger.warning("web result ingestion enqueue failed for job %s: %s", item["job_id"], type(exc).__name__)
                dispatch_errors.append(item["job_id"])
                svc.mark_import_dispatch_failed(db, run=run, result_id=UUID(item["result_id"]))
        outcome["dispatch_errors"] = dispatch_errors
    return outcome

