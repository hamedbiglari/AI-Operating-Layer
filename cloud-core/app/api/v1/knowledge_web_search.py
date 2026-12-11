"""Online web source discovery for existing knowledge and unresolved gaps."""

from __future__ import annotations

import logging
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.integrations.web_search.brave import BraveSearchError, BraveSearchProvider
from app.integrations.web_search.deepseek import DeepSeekSearchError, DeepSeekSearchProvider
from app.integrations.web_search.exa import ExaSearchError, ExaSearchProvider
from app.integrations.web_search.tavily import TavilySearchError, TavilySearchProvider
from app.integrations.web_search.serpapi import SerpApiError, SerpApiSearchProvider
from app.integrations.research.scholarly import ProviderUnavailable, knowledge_search_providers
from app.models.enums import ADMIN_ROLES, KNOWLEDGE_EDITOR_ROLES
from app.models.knowledge_web_search import KnowledgeWebSearchRun
from app.models.user import User
from app.security.dependencies import get_current_user, require_roles
from app.services import knowledge_gap_service, knowledge_service, knowledge_web_search_service as svc
from app.services.audit import record_audit_log


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/knowledge-web-search", tags=["knowledge-web-search"])
Admin = Depends(require_roles(*ADMIN_ROLES))
Editor = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES))


class CredentialIn(BaseModel):
    secret: str = Field(min_length=8, max_length=4096)
    provider: Literal["brave", "serpapi", "deepseek", "exa", "tavily", "core", "scopus", "wos_starter", "ieee_xplore", "sciencedirect", "springer_nature", "wiley_nexus"] = "brave"


class SearchRunIn(BaseModel):
    knowledge_object_id: UUID
    gap_id: UUID | None = None
    mode: Literal["saved_keywords", "manual_update", "gap_auto", "gap_manual"]
    queries: list[str] = Field(default_factory=list, max_length=5000)
    depth: int = Field(default=200, ge=1, le=200)
    query_expansion_limit: int = Field(default=20, ge=0, le=20)
    country: str = Field(default="US", min_length=2, max_length=3, pattern=r"^(?:[A-Za-z]{2}|ALL)$")
    search_lang: str = Field(default="en", min_length=2, max_length=12, pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z]{2})?$")
    selected_providers: list[str] = Field(
        default_factory=lambda: list(svc.DEFAULT_PROVIDER_SELECTION), min_length=1, max_length=31,
    )


class ResultSelectionIn(BaseModel):
    result_ids: list[UUID] = Field(default_factory=list, max_length=500)
    selected: bool | None = None
    select_all: bool | None = None
    select_top_n: int | None = Field(default=None, ge=1, le=50_000)


def _run_view(run: KnowledgeWebSearchRun) -> dict:
    return {
        "id": str(run.id),
        "knowledge_object_id": str(run.knowledge_object_id),
        "gap_id": str(run.gap_id) if run.gap_id else None,
        "mode": run.mode,
        "provider": run.provider,
        "selected_providers": run.selected_providers or [],
        "status": run.status,
        "queries": run.queries or [],
        "depth": run.requested_depth,
        "query_expansion_limit": run.query_expansion_limit,
        "query_count": len(run.queries or []),
        "processed_query_count": run.processed_query_count,
        "effective_depth": run.effective_depth,
        "provider_statuses": run.provider_statuses or {},
        "country": run.country,
        "search_lang": run.search_lang,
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
        "source_providers": sorted({str(x.get("provider")) for x in (result.matched_queries or []) if x.get("provider")}),
        "previous_result": result.previous_result,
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
        db, organization_id=user.organization_id, actor_user_id=user.id,
        secret=body.secret, provider=body.provider,
    )


@router.delete("/provider/credential", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider_credential(
    provider: Literal["brave", "serpapi", "deepseek", "exa", "tavily", "core", "scopus", "wos_starter", "ieee_xplore", "sciencedirect", "springer_nature", "wiley_nexus"] = Query(default="brave"),
    user: User = Admin, db: Session = Depends(get_db),
) -> None:
    svc.delete_credential(db, organization_id=user.organization_id,
                          actor_user_id=user.id, provider=provider)


@router.post("/provider/test")
def test_provider_credential(
    provider_id: Literal["brave", "serpapi", "deepseek", "exa", "tavily", "core", "scopus", "wos_starter", "ieee_xplore", "sciencedirect", "springer_nature", "wiley_nexus"] = Query(default="brave", alias="provider"),
    user: User = Admin, db: Session = Depends(get_db),
) -> dict:
    key = svc._decrypt_provider_key(db, user.organization_id, provider_id)
    if provider_id == "brave":
        try:
            page = BraveSearchProvider(key).search(
                query="AIOL search connection check", country="US",
                search_lang="en", count=1, offset=0,
            )
        except BraveSearchError as exc:
            return {"status": "failed", "reason": exc.kind, "message": str(exc)}
        sample_count = len(page.items)
    elif provider_id == "serpapi":
        try:
            page = SerpApiSearchProvider(key).search(
                query="AIOL search connection check", engine="google",
                country="US", search_lang="en", count=1, offset=0,
            )
        except SerpApiError as exc:
            return {"status": "failed", "reason": exc.kind, "message": str(exc)}
        sample_count = len(page.items)
    elif provider_id == "deepseek":
        try:
            page = DeepSeekSearchProvider(key).search(
                query="AIOL search connection check", search_lang="en", count=1,
            )
        except DeepSeekSearchError as exc:
            return {"status": "failed", "reason": exc.kind, "message": str(exc)}
        sample_count = len(page.items)
    elif provider_id == "exa":
        try:
            page = ExaSearchProvider(key).search(
                query="AIOL search connection check", country="US", count=1,
            )
        except ExaSearchError as exc:
            return {"status": "failed", "reason": exc.kind, "message": str(exc)}
        sample_count = len(page.items)
    elif provider_id == "tavily":
        try:
            page = TavilySearchProvider(key).search(
                query="AIOL search connection check", search_lang="en", count=1,
            )
        except TavilySearchError as exc:
            return {"status": "failed", "reason": exc.kind, "message": str(exc)}
        sample_count = len(page.items)
    else:
        scholarly = next(
            item for item in knowledge_search_providers(api_keys={provider_id: key})
            if item.name == provider_id
        )
        try:
            sample_count = len(scholarly.search("AIOL search connection check", limit=1))
        except ProviderUnavailable as exc:
            return {"status": "failed", "reason": "provider_error", "message": str(exc)}
    record_audit_log(
        db,
        organization_id=user.organization_id,
        user_id=user.id,
        action="knowledge_web_search.credential_tested",
        resource_type="knowledge_web_search_credential",
        resource_id=None,
        new_value={"provider": provider_id, "result_count": sample_count},
    )
    db.commit()
    return {"status": "connected", "sample_result_count": sample_count, "provider": provider_id}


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
        query_expansion_limit=body.query_expansion_limit,
        country=body.country.upper(),
        search_lang=body.search_lang.lower(),
        selected_providers=body.selected_providers,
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


@router.get("/runs/{run_id}")
def get_search_run(run_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return _run_view(svc.get_run(db, run_id=run_id, organization_id=user.organization_id, user_id=user.id))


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
    return {**page, "items": [_result_view(row) for row in page["items"]]}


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
    return {**page, "items": [_result_view(row) for row in page["items"]]}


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

