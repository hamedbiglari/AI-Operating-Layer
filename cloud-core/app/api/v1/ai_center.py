"""
AI Center API (REQ-AIC-*, REQ-KW-*). Tenant-scoped everywhere. Reads: any
member. Writes to the resource registry / routing / credentials: OWNER/ADMIN.
Credentials are write-only: no response model contains the secret or its
ciphertext — only `credential_set`, `credential_last4` and timestamps.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, case, func, select, or_, exists
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.integrations.memory import walrus
from app.models.ai_center import (
    CAPABILITY_SOURCES, DISCOVERY_STATUSES, ROUTING_MODES, SPEED_MODES,
    AIDiscoveryEntry, AIHealthEvent, AIJob, AIJobItem, AIModel, AIProvider,
    AIProviderAccount, AIRoutingDecision, AIRoutingPolicy, AIRoutingStep, AIWorkingMemory, KnowledgeKeyword,
)
from app.models.billing_wallet import WalletReservation
from app.models.enums import ADMIN_ROLES, KNOWLEDGE_EDITOR_ROLES
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.schemas.common import Page, PaginationParams, SortDirection, SortParams, apply_sort
from app.security.chat_ownership import (
    readable_memory_clause,
    readable_execution_clause,
    require_chat_job_owner,
    require_memory_job_owner,
)
from app.security.dependencies import get_current_user, require_roles
from app.services import ai_center_service as svc
from app.services import ai_job_service, ai_memory_service, keyword_service
from app.services.ai_discovery_seed import BASIS, ENTRIES, SOURCE
from app.services.ai_routing_service import decide
from app.services import billing_service
from app.services.audit import record_audit_log

router = APIRouter(prefix="/ai-center", tags=["ai-center"])
kw_router = APIRouter(prefix="/knowledge", tags=["knowledge-keywords"])
Admin = Depends(require_roles(*ADMIN_ROLES))


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


# ---------------- providers ----------------
class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    official_url: str | None = Field(default=None, max_length=500)
    api_base_url: str | None = Field(default=None, max_length=500)
    documentation_url: str | None = Field(default=None, max_length=500)
    adapter_key: str | None = Field(default=None, max_length=60)
    credential_method: str | None = Field(default=None, max_length=60)
    notes: str | None = None


class ProviderOut(_Out):
    id: UUID; name: str; canonical_name: str; official_url: str | None; api_base_url: str | None
    documentation_url: str | None; adapter_key: str | None; adapter_implemented: bool = False
    credential_method: str | None; verification_status: str; notes: str | None; created_at: datetime


def _provider_out(p: AIProvider) -> ProviderOut:
    o = ProviderOut.model_validate(p)
    o.adapter_implemented = svc.adapter_class(p.adapter_key) is not None
    return o


def _url_ok(u: str | None) -> None:
    if u and not u.lower().startswith("https://"):
        raise HTTPException(status_code=422, detail="Provider URLs must be https:// (they are stored, never fetched by this call)")


@router.get("/providers", response_model=Page[ProviderOut])
def list_providers(p: PaginationParams = Depends(), sort: SortParams = Depends(), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(AIProvider).where(AIProvider.organization_id == user.organization_id)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, AIProvider, sort, default_field="name", default_dir=SortDirection.ASC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[ProviderOut](items=[_provider_out(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


@router.post("/providers", response_model=ProviderOut, status_code=201)
def create_provider(body: ProviderIn, user: User = Admin, db: Session = Depends(get_db)):
    for u in (body.official_url, body.api_base_url, body.documentation_url):
        _url_ok(u)
    row = AIProvider(organization_id=user.organization_id, canonical_name=svc.canonical(body.name),
                     verification_status="identified" if body.official_url else "discovered", **body.model_dump())
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A provider with this name already exists") from None
    return _provider_out(row)


@router.get("/providers/{provider_id}", response_model=ProviderOut)
def get_provider(provider_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _provider_out(svc.get_or_404(db, AIProvider, provider_id, user.organization_id))


def _count(db: Session, stmt) -> int:
    return db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()


@router.delete("/providers/{provider_id}", status_code=204)
def delete_provider(provider_id: UUID, user: User = Admin, db: Session = Depends(get_db)):
    """Refused (409) while accounts or models of this provider exist: their rows would cascade away."""
    row = svc.get_or_404(db, AIProvider, provider_id, user.organization_id)
    org = user.organization_id
    n_acc = _count(db, select(AIProviderAccount.id).where(AIProviderAccount.organization_id == org, AIProviderAccount.provider_id == row.id))
    n_mod = _count(db, select(AIModel.id).where(AIModel.organization_id == org, AIModel.provider_id == row.id))
    if n_acc or n_mod:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Cannot delete provider: {n_acc} accounts and {n_mod} models exist. Delete them first.")
    record_audit_log(db, organization_id=org, user_id=user.id, action="ai_provider.deleted",
                     resource_type="ai_provider", resource_id=row.id, old_value={"name": row.name})
    db.delete(row)
    db.commit()
    return Response(status_code=204)


# ---------------- accounts & credentials ----------------
class AccountIn(BaseModel):
    provider_id: UUID
    label: str = Field(min_length=1, max_length=120)
    plan_name: str | None = Field(default=None, max_length=120)
    spend_limit: float | None = Field(default=None, ge=0)
    spend_limit_currency: str | None = Field(default=None, min_length=3, max_length=3)


class AccountPatch(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    plan_name: str | None = None
    spend_limit: float | None = Field(default=None, ge=0)
    spend_limit_currency: str | None = Field(default=None, min_length=3, max_length=3)


class AccountOut(_Out):
    id: UUID; provider_id: UUID; label: str; plan_name: str | None; enabled: bool
    credential_set: bool = False; credential_last4: str | None; credential_set_at: datetime | None
    credential_last_tested_at: datetime | None
    spend_limit: float | None; spend_limit_currency: str | None; created_at: datetime
    health_status: str = "unknown"; remaining_tokens: int | None = None; remaining_requests: int | None = None
    quota_reset_at: datetime | None = None; provider_name: str | None = None


def _account_out(a: AIProviderAccount, *, provider_name: str | None = None) -> AccountOut:
    o = AccountOut.model_validate(a)
    o.credential_set = bool(a.credential_ciphertext)
    o.provider_name = provider_name
    return o


def _account_values(changes: dict, account: AIProviderAccount | None = None) -> dict:
    """Normalize and validate user-visible account fields before either admin or self-service writes."""
    if "label" in changes:
        changes["label"] = (changes["label"] or "").strip()
        if not changes["label"]:
            raise HTTPException(status_code=422, detail="Account label cannot be blank")
    if "spend_limit_currency" in changes and changes["spend_limit_currency"] is not None:
        currency = changes["spend_limit_currency"].strip().upper()
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
            raise HTTPException(status_code=422, detail="Spend limit currency must be a three-letter code")
        changes["spend_limit_currency"] = currency
    limit = changes.get("spend_limit", getattr(account, "spend_limit", None))
    currency = changes.get("spend_limit_currency", getattr(account, "spend_limit_currency", None))
    if limit is not None and not currency:
        raise HTTPException(status_code=422, detail="A spend limit requires its currency")
    return changes


def _normalized_currency(value: str | None) -> str | None:
    if value is None:
        return None
    currency = value.strip().upper()
    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise HTTPException(status_code=422, detail="Currency must be a three-letter code")
    return currency


def _visible_account(db: Session, account_id: UUID, user: User) -> AIProviderAccount:
    account = svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id)
    if account.owner_user_id is not None and account.owner_user_id != user.id and user.role not in ADMIN_ROLES:
        raise HTTPException(status_code=404, detail="AI provider account not found")
    return account


@router.get("/accounts", response_model=Page[AccountOut])
def list_accounts(p: PaginationParams = Depends(), sort: SortParams = Depends(), provider_id: UUID | None = None, user: User = Admin,
                  db: Session = Depends(get_db)):
    q = select(AIProviderAccount).where(AIProviderAccount.organization_id == user.organization_id)
    if provider_id:
        q = q.where(AIProviderAccount.provider_id == provider_id)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, AIProviderAccount, sort, default_field="label", default_dir=SortDirection.ASC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[AccountOut](items=[_account_out(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


@router.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(body: AccountIn, user: User = Admin, db: Session = Depends(get_db)):
    svc.get_or_404(db, AIProvider, body.provider_id, user.organization_id)
    values = _account_values(body.model_dump())
    row = AIProviderAccount(organization_id=user.organization_id, health_status="unknown", **values)
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This provider already has an account with that label") from None
    return _account_out(row)


@router.get("/accounts/{account_id}", response_model=AccountOut)
def get_account(account_id: UUID, user: User = Admin, db: Session = Depends(get_db)):
    return _account_out(svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id))


@router.patch("/accounts/{account_id}", response_model=AccountOut)
def patch_account(account_id: UUID, body: AccountPatch, user: User = Admin, db: Session = Depends(get_db)):
    a = svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id)
    for k, v in _account_values(body.model_dump(exclude_unset=True), a).items():
        setattr(a, k, v)
    db.commit()
    return _account_out(a)


class CredentialIn(BaseModel):
    secret: str = Field(min_length=8, max_length=4096)


@router.put("/accounts/{account_id}/credential", response_model=AccountOut)
def set_credential(account_id: UUID, body: CredentialIn, user: User = Admin, db: Session = Depends(get_db)):
    """Add or rotate. The secret is encrypted at rest and never returned."""
    a = svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id)
    return _account_out(svc.set_credential(db, a, body.secret))


@router.delete("/accounts/{account_id}/credential", response_model=AccountOut)
def delete_credential(account_id: UUID, user: User = Admin, db: Session = Depends(get_db)):
    a = svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id)
    a.credential_ciphertext = a.credential_last4 = None
    a.health_status = "disconnected"
    db.commit()
    return _account_out(a)


ACTIVE_JOB_STATUSES = ("queued", "running", "pause_requested", "cancel_requested")


@router.delete("/accounts/{account_id}", status_code=204)
def delete_account(account_id: UUID, user: User = Admin, db: Session = Depends(get_db)):
    """Refused (409) while a routing step uses the account (the step would cascade away and silently change
    the policy) or an active job is forced onto it. Health events and the credential go with the account;
    past AIExecution rows keep the account id as history."""
    a = svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id)
    org = user.organization_id
    n_steps = _count(db, select(AIRoutingStep.id).where(AIRoutingStep.organization_id == org, AIRoutingStep.account_id == a.id))
    if n_steps:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Cannot delete account: referenced by {n_steps} routing steps. Update policies first.")
    n_jobs = _count(db, select(AIJob.id).where(AIJob.organization_id == org, AIJob.forced_account_id == a.id,
                                                AIJob.status.in_(ACTIVE_JOB_STATUSES)))
    if n_jobs:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Cannot delete account while jobs are active. Wait or cancel them first.")
    record_audit_log(db, organization_id=org, user_id=user.id, action="ai_provider_account.deleted",
                     resource_type="ai_provider_account", resource_id=a.id, old_value={"label": a.label})
    db.delete(a)
    db.commit()
    return Response(status_code=204)


@router.post("/accounts/{account_id}/test")
def test_account(account_id: UUID, user: User = Admin, db: Session = Depends(get_db)) -> dict:
    return svc.test_connection(db, svc.get_or_404(db, AIProviderAccount, account_id, user.organization_id))


class HealthOut(_Out):
    id: UUID; status: str; source: str; http_status: int | None; provider_code: str | None; message: str | None
    retry_after_seconds: int | None; execution_id: UUID | None; observed_at: datetime


@router.get("/accounts/{account_id}/health-events", response_model=Page[HealthOut])
def health_events(account_id: UUID, p: PaginationParams = Depends(), sort: SortParams = Depends(), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _visible_account(db, account_id, user)
    from app.models.ai_execution import AIExecution
    readable_event = or_(
        AIHealthEvent.execution_id.is_(None),
        exists(select(1).where(AIExecution.id == AIHealthEvent.execution_id,
                               AIExecution.organization_id == user.organization_id,
                               readable_execution_clause(user.id))),
    )
    q = select(AIHealthEvent).where(AIHealthEvent.organization_id == user.organization_id,
                                    AIHealthEvent.account_id == account_id, readable_event)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, AIHealthEvent, sort, default_field="observed_at", default_dir=SortDirection.DESC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[HealthOut](items=[HealthOut.model_validate(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


@router.get("/accounts/{account_id}/usage")
def account_usage(account_id: UUID, period: Literal["today", "7d", "30d", "all"] = "30d",
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    a = _visible_account(db, account_id, user)
    now = datetime.now(timezone.utc)
    since = {"today": now.replace(hour=0, minute=0, second=0, microsecond=0), "7d": now - timedelta(days=7),
             "30d": now - timedelta(days=30), "all": None}[period]
    u = svc.usage(db, a, since=since, user_id=user.id)
    if user.role not in ADMIN_ROLES and a.owner_user_id != user.id:
        u["estimated_cost"] = None
        u["cost_visible"] = False
    return {"period": period, **u}


# ---------------- self-service, owner-private provider accounts ----------------
class PersonalAccountIn(BaseModel):
    provider_id: UUID
    label: str = Field(min_length=1, max_length=120)
    secret: str = Field(min_length=8, max_length=4096)
    plan_name: str | None = Field(default=None, max_length=120)
    spend_limit: float | None = Field(default=None, ge=0)
    spend_limit_currency: str | None = Field(default=None, min_length=3, max_length=3)


@router.get("/me/accounts", response_model=list[AccountOut])
def my_accounts(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[AccountOut]:
    rows = db.execute(select(AIProviderAccount, AIProvider.name).join(
        AIProvider, AIProvider.id == AIProviderAccount.provider_id).where(
            AIProviderAccount.organization_id == user.organization_id,
            AIProviderAccount.owner_user_id == user.id).order_by(AIProvider.name, AIProviderAccount.label)
    ).all()
    return [_account_out(account, provider_name=provider_name) for account, provider_name in rows]


@router.post("/me/accounts", response_model=AccountOut, status_code=201)
def create_my_account(body: PersonalAccountIn, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)) -> AccountOut:
    provider = svc.get_or_404(db, AIProvider, body.provider_id, user.organization_id)
    if svc.adapter_class(provider.adapter_key) is None:
        raise HTTPException(status_code=422, detail="This provider has no supported API adapter yet")
    values = _account_values({
        "label": body.label, "plan_name": body.plan_name,
        "spend_limit": body.spend_limit, "spend_limit_currency": body.spend_limit_currency,
    })
    row = AIProviderAccount(
        organization_id=user.organization_id, owner_user_id=user.id, provider_id=provider.id,
        **values, health_status="unknown",
    )
    db.add(row)
    try:
        db.flush()
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                         action="ai_personal_account.created", resource_type="ai_provider_account",
                         resource_id=row.id, new_value={"provider": provider.canonical_name, "label": row.label})
        svc.set_credential(db, row, body.secret)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have an account with this label for that provider") from None
    except HTTPException:
        db.rollback()
        raise
    return _account_out(row, provider_name=provider.name)


@router.patch("/me/accounts/{account_id}", response_model=AccountOut)
def patch_my_account(account_id: UUID, body: AccountPatch, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)) -> AccountOut:
    account = _visible_account(db, account_id, user)
    if account.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="AI provider account not found")
    changes = _account_values(body.model_dump(exclude_unset=True), account)
    old_value = {}
    for key in changes:
        value = getattr(account, key)
        old_value[key] = str(value) if isinstance(value, Decimal) else value
    for key, value in changes.items():
        setattr(account, key, value)
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="ai_personal_account.updated", resource_type="ai_provider_account",
                     resource_id=account.id, old_value=old_value, new_value=changes)
    db.commit()
    provider = db.get(AIProvider, account.provider_id)
    return _account_out(account, provider_name=provider.name if provider else None)


@router.put("/me/accounts/{account_id}/credential", response_model=AccountOut)
def rotate_my_credential(account_id: UUID, body: CredentialIn, user: User = Depends(get_current_user),
                         db: Session = Depends(get_db)) -> AccountOut:
    account = _visible_account(db, account_id, user)
    if account.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="AI provider account not found")
    svc.set_credential(db, account, body.secret)
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="ai_personal_account.credential_rotated", resource_type="ai_provider_account",
                     resource_id=account.id, new_value={"provider_id": str(account.provider_id), "label": account.label})
    db.commit()
    provider = db.get(AIProvider, account.provider_id)
    return _account_out(account, provider_name=provider.name if provider else None)


@router.post("/me/accounts/{account_id}/test")
def test_my_account(account_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    account = _visible_account(db, account_id, user)
    if account.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="AI provider account not found")
    return svc.test_connection(db, account)


@router.delete("/me/accounts/{account_id}", status_code=204)
def delete_my_account(account_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Response:
    account = _visible_account(db, account_id, user)
    if account.owner_user_id != user.id:
        raise HTTPException(status_code=404, detail="AI provider account not found")
    n_steps = _count(db, select(AIRoutingStep.id).where(
        AIRoutingStep.organization_id == user.organization_id, AIRoutingStep.account_id == account.id))
    if n_steps:
        raise HTTPException(status_code=409, detail="Remove this account from your AI profiles before deleting it")
    active_jobs = _count(db, select(AIJob.id).where(
        AIJob.organization_id == user.organization_id, AIJob.forced_account_id == account.id,
        AIJob.status.in_(ACTIVE_JOB_STATUSES)))
    if active_jobs:
        raise HTTPException(status_code=409, detail="Wait for active work using this account to finish")
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="ai_personal_account.deleted", resource_type="ai_provider_account",
                     resource_id=account.id, old_value={"provider_id": str(account.provider_id), "label": account.label})
    db.delete(account)
    db.commit()
    return Response(status_code=204)


# ---------------- models ----------------
class ModelIn(BaseModel):
    provider_id: UUID
    name: str = Field(min_length=1, max_length=160)
    version: str | None = None
    capabilities: list[str] = Field(default_factory=list, max_length=20)
    modalities: list[str] = Field(default_factory=list, max_length=10)
    context_window: int | None = Field(default=None, ge=1)
    license: str | None = None
    # ADR-136: NULL = unknown. Enter what the provider documents; say where it came from.
    max_input_tokens: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, ge=1)
    rpm_limit: int | None = Field(default=None, ge=1)
    tpm_limit: int | None = Field(default=None, ge=1)
    supports_structured_output: bool | None = None
    supports_tools: bool | None = None
    capability_source: Literal[CAPABILITY_SOURCES] | None = None  # type: ignore[valid-type]


class ModelPatch(BaseModel):
    context_window: int | None = Field(default=None, ge=1)
    max_input_tokens: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, ge=1)
    rpm_limit: int | None = Field(default=None, ge=1)
    tpm_limit: int | None = Field(default=None, ge=1)
    supports_structured_output: bool | None = None
    supports_tools: bool | None = None
    capability_source: Literal[CAPABILITY_SOURCES] | None = None  # type: ignore[valid-type]


class ModelOut(_Out):
    id: UUID; provider_id: UUID; name: str; version: str | None; capabilities: list[str]; modalities: list[str]
    context_window: int | None; license: str | None; status: str; last_verified_at: datetime | None
    max_input_tokens: int | None = None; max_output_tokens: int | None = None; rpm_limit: int | None = None
    tpm_limit: int | None = None; supports_structured_output: bool | None = None; supports_tools: bool | None = None
    capability_source: str | None = None


@router.get("/models", response_model=Page[ModelOut])
def list_models(p: PaginationParams = Depends(), sort: SortParams = Depends(), provider_id: UUID | None = None, capability: str | None = None,
                search: str | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(AIModel).where(AIModel.organization_id == user.organization_id)
    if provider_id:
        q = q.where(AIModel.provider_id == provider_id)
    if capability:
        q = q.where(AIModel.capabilities.any(capability))
    if search:
        q = q.where(AIModel.name.ilike(f"%{search}%"))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, AIModel, sort, default_field="name", default_dir=SortDirection.ASC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[ModelOut](items=[ModelOut.model_validate(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


@router.post("/models", response_model=ModelOut, status_code=201)
def create_model(body: ModelIn, user: User = Admin, db: Session = Depends(get_db)):
    svc.get_or_404(db, AIProvider, body.provider_id, user.organization_id)
    row = AIModel(organization_id=user.organization_id, status="discovered", **body.model_dump())
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Model already registered for this provider") from None
    return ModelOut.model_validate(row)


@router.patch("/models/{model_id}", response_model=ModelOut)
def update_model_limits(model_id: UUID, body: ModelPatch, user: User = Admin, db: Session = Depends(get_db)):
    """ADR-136: limits change; a person corrects them here. Only the fields sent are changed (null clears one
    back to unknown), and the old and new values are audit-logged."""
    row = svc.get_or_404(db, AIModel, model_id, user.organization_id)
    changes = body.model_dump(exclude_unset=True)
    old = {k: getattr(row, k) for k in changes}
    for k, v in changes.items():
        setattr(row, k, v)
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id, action="ai_model.limits_updated",
                     resource_type="ai_model", resource_id=row.id, old_value=old, new_value=changes)
    db.commit()
    return ModelOut.model_validate(row)


@router.delete("/models/{model_id}", status_code=204)
def delete_model(model_id: UUID, user: User = Admin, db: Session = Depends(get_db)):
    """Refused (409) while a routing step names this model on an account of the same provider."""
    row = svc.get_or_404(db, AIModel, model_id, user.organization_id)
    org = user.organization_id
    n_pol = _count(db, select(AIRoutingStep.policy_id).distinct()
                   .join(AIProviderAccount, AIProviderAccount.id == AIRoutingStep.account_id)
                   .where(AIRoutingStep.organization_id == org, AIRoutingStep.model == row.name,
                          AIProviderAccount.provider_id == row.provider_id))
    if n_pol:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"Cannot delete model: referenced by {n_pol} routing policies. Update policies first.")
    record_audit_log(db, organization_id=org, user_id=user.id, action="ai_model.deleted",
                     resource_type="ai_model", resource_id=row.id, old_value={"name": row.name})
    db.delete(row)
    db.commit()
    return Response(status_code=204)


# ---------------- routing ----------------
class StepIn(BaseModel):
    account_id: UUID
    model: str = Field(min_length=1, max_length=160)
    stage: str | None = Field(default=None, max_length=60)
    required_capability: str | None = Field(default=None, max_length=40)


class PolicyIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: Literal[ROUTING_MODES]  # type: ignore[valid-type]
    steps: list[StepIn] = Field(min_length=1, max_length=50)
    max_cost_per_job: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    funding_source: Literal["legacy", "central_free", "central_credit"] = "legacy"
    speed_mode: Literal[SPEED_MODES] = "balanced"  # type: ignore[valid-type]


class StepOut(_Out):
    position: int; stage: str | None; account_id: UUID; model: str; required_capability: str | None


class PolicyOut(_Out):
    id: UUID; name: str; mode: str; funding_source: str; speed_mode: str
    max_cost_per_job: float | None; currency: str | None; steps: list[StepOut] = []


def _policy_out(db: Session, pol: AIRoutingPolicy) -> PolicyOut:
    o = PolicyOut.model_validate(pol)
    o.steps = [StepOut.model_validate(s) for s in db.execute(select(AIRoutingStep).where(
        AIRoutingStep.policy_id == pol.id).order_by(AIRoutingStep.position)).scalars()]
    return o


def _policies_out(db: Session, policies: list[AIRoutingPolicy]) -> list[PolicyOut]:
    """Serialize a profile collection with one step query, not one query per profile."""
    if not policies:
        return []
    policy_ids = [policy.id for policy in policies]
    steps = db.execute(select(AIRoutingStep).where(
        AIRoutingStep.policy_id.in_(policy_ids)
    ).order_by(AIRoutingStep.policy_id, AIRoutingStep.position)).scalars().all()
    by_policy: dict[UUID, list[StepOut]] = {}
    for step in steps:
        by_policy.setdefault(step.policy_id, []).append(StepOut.model_validate(step))
    outputs = []
    for policy in policies:
        out = PolicyOut.model_validate(policy)
        out.steps = by_policy.get(policy.id, [])
        outputs.append(out)
    return outputs


def _visible_policy(db: Session, policy_id: UUID, user: User) -> AIRoutingPolicy:
    policy = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    if policy.owner_user_id is not None and policy.owner_user_id != user.id and user.role not in ADMIN_ROLES:
        raise HTTPException(status_code=404, detail="AI routing policy not found")
    return policy


def _validate_policy(mode: str, steps: list) -> None:
    """The mode's own rules. Applied identically on create and on every edit, so a policy can never be
    edited into a shape that could not have been created."""
    if not steps:
        raise HTTPException(status_code=422, detail="a routing policy needs at least one step")
    if len(steps) > 50:
        raise HTTPException(status_code=422, detail="a routing policy takes at most 50 steps")
    if mode == "manual_single" and len(steps) != 1:
        raise HTTPException(status_code=422, detail="manual_single takes exactly one step")
    if mode == "stage_manual" and any(s.stage is None for s in steps):
        raise HTTPException(status_code=422, detail="stage_manual requires a stage on every step")


def _steps_of(db: Session, policy_id: UUID) -> list[AIRoutingStep]:
    return list(db.execute(select(AIRoutingStep).where(AIRoutingStep.policy_id == policy_id)
                           .order_by(AIRoutingStep.position)).scalars())


def _renumber(db: Session, steps: list[AIRoutingStep]) -> None:
    """Positions stay 0..n-1 with no gaps. Two passes with a flush between them, because
    (policy_id, position) is unique: moving straight to the final numbers would collide with a row that has
    not moved yet, and without the flush both passes would be sent as one statement."""
    for i, s in enumerate(steps):
        s.position = -(i + 1)
    db.flush()
    for i, s in enumerate(steps):
        s.position = i
    db.flush()


@router.post("/routing-policies", response_model=PolicyOut, status_code=201)
def create_policy(body: PolicyIn, user: User = Admin, db: Session = Depends(get_db)):
    _validate_policy(body.mode, body.steps)
    currency = _normalized_currency(body.currency)
    if body.max_cost_per_job is not None and currency is None:
        raise HTTPException(status_code=422, detail="A per-job cost limit requires its currency")
    for s in body.steps:
        account = svc.get_or_404(db, AIProviderAccount, s.account_id, user.organization_id)
        if account.owner_user_id is not None:
            raise HTTPException(status_code=422, detail="Organization policies can only use organization-owned accounts")
    pol = AIRoutingPolicy(organization_id=user.organization_id, name=body.name, mode=body.mode,
                          funding_source=body.funding_source, speed_mode=body.speed_mode,
                          max_cost_per_job=body.max_cost_per_job, currency=currency)
    db.add(pol)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A routing policy with this name already exists") from None
    for i, s in enumerate(body.steps):
        db.add(AIRoutingStep(organization_id=user.organization_id, policy_id=pol.id, owner_user_id=None,
                             position=i, **s.model_dump()))
    db.commit()
    return _policy_out(db, pol)


@router.get("/routing-policies", response_model=Page[PolicyOut])
def list_policies(p: PaginationParams = Depends(), sort: SortParams = Depends(), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(AIRoutingPolicy).where(AIRoutingPolicy.organization_id == user.organization_id)
    if user.role not in ADMIN_ROLES:
        q = q.where(or_(AIRoutingPolicy.owner_user_id.is_(None), AIRoutingPolicy.owner_user_id == user.id))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, AIRoutingPolicy, sort, default_field="name", default_dir=SortDirection.ASC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[PolicyOut](items=[_policy_out(db, r) for r in rows], total=total, limit=p.limit, offset=p.offset)


# ---------------- self-service AI profiles and source selection ----------------
class PersonalProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mode: Literal[ROUTING_MODES]  # type: ignore[valid-type]
    speed_mode: Literal[SPEED_MODES] = "balanced"  # type: ignore[valid-type]
    steps: list[StepIn] = Field(min_length=1, max_length=50)
    max_cost_per_job: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)


class PersonalProfilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    mode: Literal[ROUTING_MODES] | None = None  # type: ignore[valid-type]
    speed_mode: Literal[SPEED_MODES] | None = None  # type: ignore[valid-type]
    steps: list[StepIn] | None = Field(default=None, min_length=1, max_length=50)
    max_cost_per_job: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    clear_max_cost: bool = False


class SourceSelectionIn(BaseModel):
    policy_id: UUID | None


@router.get("/me/config")
def my_ai_config(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    providers = db.execute(select(AIProvider).where(
        AIProvider.organization_id == user.organization_id).order_by(AIProvider.name)).scalars().all()
    accounts = db.execute(select(AIProviderAccount, AIProvider.name).join(
        AIProvider, AIProvider.id == AIProviderAccount.provider_id).where(
            AIProviderAccount.organization_id == user.organization_id,
            AIProviderAccount.owner_user_id == user.id).order_by(AIProvider.name, AIProviderAccount.label)
    ).all()
    personal = db.execute(select(AIRoutingPolicy).where(
        AIRoutingPolicy.organization_id == user.organization_id,
        AIRoutingPolicy.owner_user_id == user.id).order_by(AIRoutingPolicy.name)).scalars().all()
    central = db.execute(select(AIRoutingPolicy).where(
        AIRoutingPolicy.organization_id == user.organization_id,
        AIRoutingPolicy.owner_user_id.is_(None),
        AIRoutingPolicy.funding_source.in_(("central_free", "central_credit"))
    ).order_by(AIRoutingPolicy.funding_source, AIRoutingPolicy.name)).scalars().all()
    pref = db.execute(select(UserPreferences).where(
        UserPreferences.organization_id == user.organization_id,
        UserPreferences.user_id == user.id)).scalar_one_or_none()
    wallet = billing_service.wallet(db, user.organization_id)
    wallet_view = billing_service.balances(db, wallet)
    provider_rows = [_provider_out(row) for row in providers]
    account_rows = [_account_out(row, provider_name=name) for row, name in accounts]
    personal_profiles = [row.model_dump(mode="json") for row in _policies_out(db, personal)]
    shared_sources = [row.model_dump(mode="json") for row in _policies_out(db, central)]
    shared_account_ids = {UUID(step["account_id"]) for source in shared_sources for step in source["steps"]}
    shared_accounts = {}
    if shared_account_ids:
        rows = db.execute(select(AIProviderAccount, AIProvider.name).join(
            AIProvider, AIProvider.id == AIProviderAccount.provider_id).where(
                AIProviderAccount.organization_id == user.organization_id,
                AIProviderAccount.owner_user_id.is_(None),
                AIProviderAccount.id.in_(shared_account_ids),
            )).all()
        shared_accounts = {
            str(account.id): {
                "id": str(account.id), "provider": provider_name, "label": account.label,
                "enabled": account.enabled, "health_status": account.health_status,
                "remaining_tokens": account.remaining_tokens, "remaining_requests": account.remaining_requests,
                "quota_reset_at": account.quota_reset_at,
            }
            for account, provider_name in rows
        }
    for source in shared_sources:
        source["resources"] = [shared_accounts[step["account_id"]]
                               for step in source["steps"] if step["account_id"] in shared_accounts]

    account_ids = [account.id for account, _name in accounts]
    account_usage: dict[str, dict] = {}
    usage_month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if account_ids:
        from app.models.ai_execution import AIExecution

        usage_currency = func.upper(AIExecution.currency)
        unreported_terminal_usage = and_(
            AIExecution.status != "running",
            AIExecution.estimated_provider_cost.is_(None),
            AIExecution.actual_provider_cost.is_(None),
            or_(AIExecution.stop_reason.is_(None), AIExecution.stop_reason.not_in(
                ("RATE_LIMIT", "QUOTA_EXHAUSTED", "AUTHENTICATION_FAILED")
            )),
        )
        held_cost = case(
            (AIExecution.status == "running", AIExecution.account_spend_hold),
            (unreported_terminal_usage, AIExecution.account_spend_hold),
            else_=0,
        )
        recorded_cost = func.coalesce(AIExecution.actual_provider_cost, AIExecution.estimated_provider_cost)
        usage_rows = db.execute(select(
            AIExecution.provider_account_id, usage_currency, func.count(AIExecution.id),
            func.count(AIExecution.input_tokens), func.sum(AIExecution.input_tokens),
            func.sum(AIExecution.output_tokens), func.count(recorded_cost),
            func.sum(recorded_cost), func.sum(held_cost),
        ).where(
            AIExecution.organization_id == user.organization_id,
            AIExecution.user_id == user.id,
            AIExecution.provider_account_id.in_(account_ids),
            AIExecution.started_at >= usage_month_start,
        ).group_by(AIExecution.provider_account_id, usage_currency)).all()
        for account_id, currency, requests, token_reports, input_tokens, output_tokens, cost_reports, cost, reserved in usage_rows:
            row = account_usage.setdefault(str(account_id), {
                "requests": 0, "input_tokens": 0, "output_tokens": 0, "token_reports": 0,
                "costs_by_currency": [], "reserved_costs_by_currency": [],
            })
            row["requests"] += requests
            row["token_reports"] += token_reports
            row["input_tokens"] += int(input_tokens or 0)
            row["output_tokens"] += int(output_tokens or 0)
            if cost_reports:
                row["costs_by_currency"].append({"currency": currency, "estimated_cost": float(cost)})
            if reserved:
                row["reserved_costs_by_currency"].append({"currency": currency, "amount": float(reserved)})
        for row in account_usage.values():
            if row["token_reports"] == 0:
                row["input_tokens"] = row["output_tokens"] = None
            if len(row["costs_by_currency"]) == 1:
                cost_row = row["costs_by_currency"][0]
                row["currency"], row["estimated_cost"] = cost_row["currency"], cost_row["estimated_cost"]
            else:
                row["currency"], row["estimated_cost"] = None, None
    db.commit()
    return {
        "providers": [row.model_dump(mode="json") for row in provider_rows],
        "accounts": [{**row.model_dump(mode="json"),
                      "monthly_usage": account_usage.get(str(row.id), {
                          "requests": 0, "input_tokens": None, "output_tokens": None,
                          "estimated_cost": None, "currency": None, "costs_by_currency": [],
                          "reserved_costs_by_currency": [],
                      })} for row in account_rows],
        "usage_month_start": usage_month_start,
        "personal_profiles": personal_profiles,
        "shared_sources": shared_sources,
        "selection": {
            "policy_id": str(pref.selected_ai_policy_id) if pref and pref.selected_ai_policy_id else None,
            "funding_source": next((row.funding_source for row in [*personal, *central]
                                     if pref and row.id == pref.selected_ai_policy_id), None),
        },
        "wallet": {**wallet_view, "payment_provider": billing_service.provider_status()},
    }


@router.post("/me/profiles", response_model=PolicyOut, status_code=201)
def create_my_profile(body: PersonalProfileIn, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)) -> PolicyOut:
    _validate_policy(body.mode, body.steps)
    currency = _normalized_currency(body.currency)
    if body.max_cost_per_job is not None and currency is None:
        raise HTTPException(status_code=422, detail="A per-job cost limit requires its currency")
    accounts: list[AIProviderAccount] = []
    for step in body.steps:
        account = _visible_account(db, step.account_id, user)
        if account.owner_user_id != user.id:
            raise HTTPException(status_code=422, detail="Personal profiles can only use your own provider accounts")
        accounts.append(account)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Profile name cannot be blank")
    policy = AIRoutingPolicy(
        organization_id=user.organization_id, owner_user_id=user.id, name=name, mode=body.mode,
        funding_source="personal", speed_mode=body.speed_mode,
        max_cost_per_job=body.max_cost_per_job, currency=currency,
    )
    db.add(policy)
    try:
        db.flush()
        for position, step in enumerate(body.steps):
            db.add(AIRoutingStep(organization_id=user.organization_id, policy_id=policy.id,
                                 owner_user_id=user.id, position=position, **step.model_dump()))
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                         action="ai_personal_profile.created", resource_type="ai_routing_policy",
                         resource_id=policy.id, new_value={"name": name, "mode": body.mode,
                                                           "speed_mode": body.speed_mode,
                                                           "step_count": len(accounts)})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have a profile with this name") from None
    return _policy_out(db, policy)


@router.patch("/me/profiles/{policy_id}", response_model=PolicyOut)
def update_my_profile(policy_id: UUID, body: PersonalProfilePatch, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)) -> PolicyOut:
    policy = _visible_policy(db, policy_id, user)
    if policy.owner_user_id != user.id or policy.funding_source != "personal":
        raise HTTPException(status_code=404, detail="Personal AI profile not found")
    active_jobs = _count(db, select(AIJob.id).where(
        AIJob.organization_id == user.organization_id, AIJob.policy_id == policy.id,
        AIJob.status.in_(ACTIVE_JOB_STATUSES)))
    if active_jobs:
        raise HTTPException(status_code=409, detail="Wait for active work using this profile to finish before editing it")
    data = body.model_dump(exclude_unset=True)
    clear = data.pop("clear_max_cost", False)
    if "currency" in data and data["currency"] is not None:
        data["currency"] = _normalized_currency(data["currency"])
    effective_limit = None if clear else data.get("max_cost_per_job", policy.max_cost_per_job)
    effective_currency = data.get("currency", policy.currency)
    if effective_limit is not None and effective_currency is None and (
        "max_cost_per_job" in data or "currency" in data
    ):
        raise HTTPException(status_code=422, detail="A per-job cost limit requires its currency")
    new_steps = data.pop("steps", None)
    effective_steps = new_steps if new_steps is not None else _steps_of(db, policy.id)
    effective_mode = data.get("mode") or policy.mode
    _validate_policy(effective_mode, effective_steps)
    if new_steps is not None:
        for step in new_steps:
            account = _visible_account(db, step.account_id, user)
            if account.owner_user_id != user.id:
                raise HTTPException(status_code=422, detail="Personal profiles can only use your own provider accounts")
    if "name" in data:
        data["name"] = data["name"].strip()
        if not data["name"]:
            raise HTTPException(status_code=422, detail="Profile name cannot be blank")
    old_value = {"name": policy.name, "mode": policy.mode, "speed_mode": policy.speed_mode,
                 "max_cost_per_job": str(policy.max_cost_per_job) if policy.max_cost_per_job is not None else None,
                 "currency": policy.currency, "step_count": len(_steps_of(db, policy.id))}
    if "mode" in data and data["mode"] is not None:
        policy.mode = data.pop("mode")
    for field in ("name", "speed_mode", "max_cost_per_job", "currency"):
        if field in data and data[field] is not None:
            setattr(policy, field, data[field])
    if new_steps is not None:
        for old_step in _steps_of(db, policy.id):
            db.delete(old_step)
        db.flush()
        for position, step in enumerate(new_steps):
            db.add(AIRoutingStep(organization_id=user.organization_id, policy_id=policy.id,
                                 owner_user_id=user.id, position=position, **step.model_dump()))
    if clear:
        policy.max_cost_per_job = None
    try:
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                         action="ai_personal_profile.updated", resource_type="ai_routing_policy",
                         resource_id=policy.id, old_value=old_value,
                         new_value={"name": policy.name, "mode": policy.mode, "speed_mode": policy.speed_mode,
                                    "max_cost_per_job": str(policy.max_cost_per_job) if policy.max_cost_per_job is not None else None,
                                    "currency": policy.currency,
                                    "step_count": len(effective_steps)})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have a profile with this name") from None
    return _policy_out(db, policy)


@router.delete("/me/profiles/{policy_id}", status_code=204)
def delete_my_profile(policy_id: UUID, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)) -> Response:
    policy = _visible_policy(db, policy_id, user)
    if policy.owner_user_id != user.id or policy.funding_source != "personal":
        raise HTTPException(status_code=404, detail="Personal AI profile not found")
    if db.scalar(select(func.count()).select_from(AIJob).where(AIJob.policy_id == policy.id)):
        raise HTTPException(status_code=409, detail="This profile has execution history; it is kept for audit records")
    pref = db.scalar(select(UserPreferences).where(
        UserPreferences.organization_id == user.organization_id,
        UserPreferences.user_id == user.id).with_for_update())
    if pref and pref.selected_ai_policy_id == policy.id:
        pref.selected_ai_policy_id = None
        pref.selected_ai_policy_owner_user_id = None
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="ai_personal_profile.deleted", resource_type="ai_routing_policy",
                     resource_id=policy.id, old_value={"name": policy.name})
    db.delete(policy)
    db.commit()
    return Response(status_code=204)


@router.put("/me/selection")
def select_ai_source(body: SourceSelectionIn, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)) -> dict:
    policy = _visible_policy(db, body.policy_id, user) if body.policy_id else None
    if policy is not None:
        if policy.funding_source not in ("personal", "central_free", "central_credit"):
            raise HTTPException(status_code=422, detail="This routing policy is not a selectable AI source")
        if policy.funding_source == "personal" and policy.owner_user_id != user.id:
            raise HTTPException(status_code=404, detail="Personal AI profile not found")
        if policy.funding_source != "personal" and policy.owner_user_id is not None:
            raise HTTPException(status_code=422, detail="Shared AI sources must be organization-owned")
    pref = db.scalar(select(UserPreferences).where(
        UserPreferences.organization_id == user.organization_id,
        UserPreferences.user_id == user.id).with_for_update())
    if pref is None:
        pref = UserPreferences(organization_id=user.organization_id, user_id=user.id,
                              language="en", theme="system", usage_alert_threshold=80)
        db.add(pref)
    pref.selected_ai_policy_id = policy.id if policy else None
    pref.selected_ai_policy_owner_user_id = policy.owner_user_id if policy else None
    db.flush()
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="ai_source.selected", resource_type="user_preferences", resource_id=pref.id,
                     new_value={"policy_id": str(policy.id) if policy else None,
                                "funding_source": policy.funding_source if policy else None})
    db.commit()
    return {"policy_id": str(policy.id) if policy else None,
            "funding_source": policy.funding_source if policy else None,
            "name": policy.name if policy else None}


@router.get("/me/executions")
def my_ai_executions(p: PaginationParams = Depends(), user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)) -> dict:
    from app.models.ai_execution import AIExecution

    stmt = select(AIExecution, AIJob.job_key, AIProviderAccount.label, AIProvider.name,
                  AIRoutingPolicy.funding_source, WalletReservation).join(
        AIJob, and_(AIJob.id == AIExecution.ai_job_id, AIJob.organization_id == AIExecution.organization_id)
    ).join(AIRoutingPolicy, and_(AIRoutingPolicy.id == AIJob.policy_id,
                                 AIRoutingPolicy.organization_id == AIJob.organization_id)
    ).outerjoin(AIProviderAccount, and_(AIProviderAccount.id == AIExecution.provider_account_id,
                                        AIProviderAccount.organization_id == AIExecution.organization_id)
    ).outerjoin(AIProvider, and_(AIProvider.id == AIProviderAccount.provider_id,
                                 AIProvider.organization_id == AIProviderAccount.organization_id)
    ).outerjoin(WalletReservation, and_(WalletReservation.id == AIExecution.wallet_reservation_id,
                                        WalletReservation.organization_id == AIExecution.organization_id)).where(
        AIExecution.organization_id == user.organization_id, AIExecution.user_id == user.id,
        AIJob.created_by_user_id == user.id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(AIExecution.started_at.desc(), AIExecution.id.desc())
                      .limit(p.limit).offset(p.offset)).all()
    items = []
    for execution, job_key, account_label, provider_name, funding_source, reservation in rows:
        items.append({
            "id": str(execution.id), "job_key": job_key, "provider": provider_name or execution.provider,
            "account": account_label, "model": execution.model, "funding_source": funding_source,
            "status": execution.status, "operation_type": execution.operation_type,
            "started_at": execution.started_at, "completed_at": execution.completed_at,
            "duration_ms": execution.duration_ms, "input_tokens": execution.input_tokens,
            "output_tokens": execution.output_tokens, "actual_provider_cost": execution.actual_provider_cost,
            "estimated_provider_cost": execution.estimated_provider_cost,
            "currency": execution.currency, "attempt_reason": execution.attempt_reason,
            "stop_reason": execution.stop_reason or execution.error_code,
            "wallet_charge_cents": reservation.settled_cents if reservation and reservation.status == "settled" else None,
            "wallet_hold_cents": reservation.amount_cents if reservation and reservation.status == "held" else 0,
        })
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


@router.post("/me/executions/refresh", status_code=204)
def record_my_execution_history_refresh(user: User = Depends(get_current_user),
                                        db: Session = Depends(get_db)) -> Response:
    """Record an explicit user refresh separately from automatic history reads and pagination."""
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="ai_execution_history.refreshed", resource_type="ai_execution_history",
                     resource_id=None, new_value={"source": "ai_profile_panel"})
    db.commit()
    return Response(status_code=204)


@router.get("/me/notifications")
def my_ai_notifications(after_at: datetime | None = None, after_id: UUID | None = None,
                        limit: int = Query(default=100, ge=1, le=100),
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """Replay this user's persisted provider-switch notices after a dropped live stream.

    The audit log is the durable source. The compound timestamp/id cursor remains usable if an older audit row
    is archived or pruned, and the user/org filters prevent cross-account replay.
    """
    if (after_at is None) != (after_id is None):
        raise HTTPException(status_code=422, detail="after_at and after_id must be provided together")
    from app.models.audit_log import AuditLog

    stmt = select(AuditLog).where(
        AuditLog.organization_id == user.organization_id,
        AuditLog.user_id == user.id,
        AuditLog.action == "ai.provider_switched",
    )
    if after_at is not None and after_id is not None:
        stmt = stmt.where(or_(AuditLog.created_at > after_at,
                              and_(AuditLog.created_at == after_at, AuditLog.id > after_id)))
        rows = db.scalars(stmt.order_by(AuditLog.created_at, AuditLog.id).limit(limit + 1)).all()
        has_more = len(rows) > limit
        rows = rows[:limit]
    else:
        # A first install or cleared local cursor shows the latest notices, not an unbounded old audit archive.
        rows = list(reversed(db.scalars(stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                                       .limit(limit)).all()))
        has_more = False
    items = []
    for row in rows:
        data = row.new_value or {}
        items.append({
            "id": str(row.id), "created_at": row.created_at, "type": "ai_provider_switched",
            "data": {key: data.get(key) for key in ("provider", "account", "model", "reason", "funding_source")},
        })
    last = rows[-1] if rows else None
    return {
        "items": items, "has_more": has_more,
        "next_after_at": last.created_at if last else after_at,
        "next_after_id": str(last.id) if last else (str(after_id) if after_id else None),
    }


class PolicyPatch(BaseModel):
    """Rename a policy, change its mode, or set its cost ceiling. Steps are managed through their own
    endpoints, so an edit cannot silently discard them."""
    name: str | None = Field(default=None, min_length=1, max_length=120)
    mode: Literal[ROUTING_MODES] | None = None  # type: ignore[valid-type]
    funding_source: Literal["legacy", "central_free", "central_credit"] | None = None
    speed_mode: Literal[SPEED_MODES] | None = None  # type: ignore[valid-type]
    max_cost_per_job: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    clear_max_cost: bool = False


class StepMove(BaseModel):
    position: int = Field(ge=0)


@router.get("/routing-policies/{policy_id}", response_model=PolicyOut)
def get_policy(policy_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _policy_out(db, _visible_policy(db, policy_id, user))


@router.patch("/routing-policies/{policy_id}", response_model=PolicyOut)
def update_policy(policy_id: UUID, body: PolicyPatch, user: User = Admin, db: Session = Depends(get_db)):
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    data = body.model_dump(exclude_unset=True)
    clear = data.pop("clear_max_cost", False)
    if "currency" in data and data["currency"] is not None:
        data["currency"] = _normalized_currency(data["currency"])
    effective_limit = None if clear else data.get("max_cost_per_job", pol.max_cost_per_job)
    effective_currency = data.get("currency", pol.currency)
    if effective_limit is not None and effective_currency is None and (
        "max_cost_per_job" in data or "currency" in data
    ):
        raise HTTPException(status_code=422, detail="A per-job cost limit requires its currency")
    if "mode" in data and data["mode"] is not None:
        _validate_policy(data["mode"], _steps_of(db, pol.id))     # the new mode must fit the steps it already has
        pol.mode = data["mode"]
    if "funding_source" in data and data["funding_source"] is not None:
        if data["funding_source"] != pol.funding_source and db.scalar(
            select(func.count()).select_from(AIJob).where(AIJob.policy_id == pol.id)
        ):
            raise HTTPException(status_code=409, detail="Funding source is fixed after a policy has been used; create a new policy")
        pol.funding_source = data["funding_source"]
    if "speed_mode" in data and data["speed_mode"] is not None:
        pol.speed_mode = data["speed_mode"]
    for field in ("name", "max_cost_per_job", "currency"):
        if field in data and data[field] is not None:
            setattr(pol, field, data[field])
    if clear:
        pol.max_cost_per_job = None
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A routing policy with this name already exists") from None
    db.commit()
    return _policy_out(db, pol)


@router.delete("/routing-policies/{policy_id}", status_code=204)
def delete_policy(policy_id: UUID, user: User = Admin, db: Session = Depends(get_db)) -> Response:
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    used = db.execute(select(func.count()).select_from(AIJob).where(AIJob.policy_id == pol.id)).scalar_one()
    if used:
        raise HTTPException(status_code=409, detail="This policy has jobs; it is kept so their history stays readable")
    db.delete(pol)
    db.commit()
    return Response(status_code=204)


@router.post("/routing-policies/{policy_id}/steps", response_model=PolicyOut, status_code=201)
def add_step(policy_id: UUID, body: StepIn, user: User = Admin, db: Session = Depends(get_db)):
    """Appends a step at the end of the order."""
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    account = svc.get_or_404(db, AIProviderAccount, body.account_id, user.organization_id)
    if account.owner_user_id != pol.owner_user_id:
        raise HTTPException(status_code=422, detail="A routing profile can only use accounts with the same owner")
    steps = _steps_of(db, pol.id)
    _validate_policy(pol.mode, steps + [body])
    db.add(AIRoutingStep(organization_id=user.organization_id, policy_id=pol.id,
                         owner_user_id=pol.owner_user_id, position=len(steps), **body.model_dump()))
    db.commit()
    return _policy_out(db, pol)


@router.patch("/routing-policies/{policy_id}/steps/{position}", response_model=PolicyOut)
def update_step(policy_id: UUID, position: int, body: StepIn, user: User = Admin, db: Session = Depends(get_db)):
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    account = svc.get_or_404(db, AIProviderAccount, body.account_id, user.organization_id)
    if account.owner_user_id != pol.owner_user_id:
        raise HTTPException(status_code=422, detail="A routing profile can only use accounts with the same owner")
    steps = _steps_of(db, pol.id)
    step = next((s for s in steps if s.position == position), None)
    if step is None:
        raise HTTPException(status_code=404, detail="No step at that position")
    _validate_policy(pol.mode, [body if s.position == position else s for s in steps])
    for k, v in body.model_dump().items():
        setattr(step, k, v)
    db.commit()
    return _policy_out(db, pol)


@router.post("/routing-policies/{policy_id}/steps/{position}/move", response_model=PolicyOut)
def move_step(policy_id: UUID, position: int, body: StepMove, user: User = Admin, db: Session = Depends(get_db)):
    """Moves one step to another position; everything between it and its destination shifts by one.
    This is how an admin sets which provider is tried first."""
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    steps = _steps_of(db, pol.id)
    step = next((s for s in steps if s.position == position), None)
    if step is None:
        raise HTTPException(status_code=404, detail="No step at that position")
    if body.position >= len(steps):
        raise HTTPException(status_code=422, detail=f"position must be between 0 and {len(steps) - 1}")
    steps.remove(step)
    steps.insert(body.position, step)
    _renumber(db, steps)
    db.commit()
    return _policy_out(db, pol)


@router.delete("/routing-policies/{policy_id}/steps/{position}", response_model=PolicyOut)
def delete_step(policy_id: UUID, position: int, user: User = Admin, db: Session = Depends(get_db)):
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    steps = _steps_of(db, pol.id)
    step = next((s for s in steps if s.position == position), None)
    if step is None:
        raise HTTPException(status_code=404, detail="No step at that position")
    remaining = [s for s in steps if s is not step]
    _validate_policy(pol.mode, remaining)          # refuses to leave the policy in a shape it could not be created in
    db.delete(step)
    db.flush()
    _renumber(db, remaining)
    db.commit()
    return _policy_out(db, pol)


@router.get("/routing-policies/{policy_id}/preview")
def preview(policy_id: UUID, stage: str | None = None, capability: str | None = None,
            user: User = Admin, db: Session = Depends(get_db)) -> dict:
    """Why would this policy pick what it picks right now? (not persisted)"""
    pol = svc.get_or_404(db, AIRoutingPolicy, policy_id, user.organization_id)
    d = decide(db, organization_id=user.organization_id, policy=pol, stage=stage, capability=capability, persist=False)
    return {"mode": pol.mode, "stage": stage, "chosen": next((e for e in d.explanation if e["verdict"] == "chosen"), None),
            "stop_reason": d.stop_reason, "candidates": d.explanation}


@router.get("/routing-decisions")
def routing_decisions(job_key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    _job(db, user, job_key)
    rows = db.execute(select(AIRoutingDecision).where(AIRoutingDecision.organization_id == user.organization_id,
                                                      AIRoutingDecision.job_key == job_key).order_by(AIRoutingDecision.created_at)).scalars()
    return [{"id": str(r.id), "trigger": r.trigger, "mode": r.mode, "stage": r.stage, "chosen_account_id": str(r.chosen_account_id) if r.chosen_account_id else None,
             "chosen_model": r.chosen_model, "explanation": r.explanation, "at": r.created_at.isoformat()} for r in rows]


# ---------------- jobs ----------------
class ItemIn(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=200_000)
    source_id: UUID | None = None
    document_id: UUID | None = None
    # ADR-135: keys of items in this job that must complete first (task DAG; checked acyclic).
    depends_on: list[str] = Field(default_factory=list, max_length=100)


class JobIn(BaseModel):
    job_key: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=1000)
    policy_id: UUID
    stage: str | None = None
    # Set for background work: the tenant's BackgroundTaskPolicy is then enforced (ADR-095).
    task_type: str | None = Field(default=None, max_length=80)
    knowledge_object_id: UUID | None = None
    # ADR-134: 'ktp_v1' = each item returns a Knowledge Transfer Package that is validated and reconciled.
    output_contract: Literal["ktp_v1"] | None = None
    items: list[ItemIn] = Field(min_length=1, max_length=1000)


def _job_view(db: Session, job: AIJob) -> dict:
    counts = ai_job_service._counts(db, job)
    return {"id": str(job.id), "job_key": job.job_key, "goal": job.goal, "stage": job.stage, "status": job.status,
            "stop_reason": job.stop_reason, "retry_count": job.retry_count, "switch_count": job.switch_count, "task_type": job.task_type, "policy_id": str(job.policy_id),
            "resume_after": job.resume_after.isoformat() if job.resume_after and job.status == "blocked" else None,
            "auto_resume_count": job.auto_resume_count, "worker_lease_active": job.lease_owner is not None,
            "output_contract": job.output_contract, **counts}


def _run_in_background(job_id: UUID) -> None:
    from app.workers.tasks import run_ai_job
    run_ai_job.delay(str(job_id))


@router.post("/jobs", status_code=202)
def create_job(body: JobIn, background: BackgroundTasks, user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
               db: Session = Depends(get_db)) -> dict:
    if body.job_key.startswith(ai_job_service.RESERVED_PUBLIC_JOB_KEY_PREFIXES):
        raise HTTPException(status_code=422, detail="This job key prefix is reserved for internal jobs")
    if body.output_contract is not None:
        if body.knowledge_object_id is None:
            raise HTTPException(status_code=422, detail="output_contract needs knowledge_object_id")
        from app.services.knowledge_service import get_knowledge_object_or_404
        get_knowledge_object_or_404(db, object_id=body.knowledge_object_id, organization_id=user.organization_id)
    try:
        job, created = ai_job_service.create_job(db, organization_id=user.organization_id, job_key=body.job_key,
                                                 goal=body.goal, policy_id=body.policy_id, stage=body.stage,
                                                 user_id=user.id, knowledge_object_id=body.knowledge_object_id,
                                                 task_type=body.task_type, output_contract=body.output_contract,
                                                 items=[i.model_dump() for i in body.items])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    require_chat_job_owner(job, user.id)
    if created:
        background.add_task(_run_in_background, job.id)
    return {"created": created, **_job_view(db, job)}


def _job(db: Session, user: User, job_key: str) -> AIJob:
    job = db.execute(select(AIJob).where(AIJob.organization_id == user.organization_id, AIJob.job_key == job_key)).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="AI job not found")
    require_chat_job_owner(job, user.id)
    return job


@router.get("/jobs/{job_key}")
def get_job(job_key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return _job_view(db, _job(db, user, job_key))


class ControlIn(BaseModel):
    action: Literal["pause", "resume", "cancel", "switch"]
    account_id: UUID | None = None


@router.post("/jobs/{job_key}/control", status_code=202)
def control_job(job_key: str, body: ControlIn, background: BackgroundTasks,
                user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)), db: Session = Depends(get_db)) -> dict:
    job = _job(db, user, job_key)
    if job.chat_conversation_id is not None:
        db.refresh(job, with_for_update=True)
        if job.chat_deleted_at is not None:
            raise HTTPException(status_code=404, detail="Job not found")
    if body.action == "resume":
        if job.status not in ("paused", "blocked"):
            raise HTTPException(status_code=409, detail=f"Job is {job.status}; only a paused or blocked job can be resumed")
        # A person resuming starts a fresh allowance of automatic resumes (ADR-131).
        job.status, job.resume_after, job.auto_resume_count = "queued", None, 0
        db.commit()
        background.add_task(_run_in_background, job.id)
    else:
        if body.action == "switch" and body.account_id is None:
            raise HTTPException(status_code=422, detail="switch needs account_id")
        try:
            ai_job_service.request_control(db, job, body.action, account_id=body.account_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    return _job_view(db, job)


@router.get("/jobs/{job_key}/handoff")
def job_handoff(job_key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    _job(db, user, job_key)
    m = ai_memory_service.latest(db, organization_id=user.organization_id, job_key=job_key, kind="ai_handoff") \
        or ai_memory_service.latest(db, organization_id=user.organization_id, job_key=job_key, kind="processing_checkpoint")
    if m is None:
        raise HTTPException(status_code=404, detail="No checkpoint yet")
    return {"kind": m.kind, "version": m.version, "package": m.content}


class MemoryOut(_Out):
    id: UUID; kind: str; version: int; status: str; stage: str | None; item_key: str | None; content: dict
    created_by: str; provenance: dict; created_at: datetime; superseded_by_id: UUID | None = None


class MemoryTransitionIn(BaseModel):
    status: Literal["validated", "active", "archived"]
    reason: str | None = Field(default=None, max_length=500)


@router.post("/memory/{memory_id}/status", response_model=MemoryOut)
def memory_transition(memory_id: UUID, body: MemoryTransitionIn, user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
                      db: Session = Depends(get_db)):
    """ADR-133: a person validates, activates or archives a memory record. It never becomes a claim."""
    row = svc.get_or_404(db, AIWorkingMemory, memory_id, user.organization_id)
    require_memory_job_owner(
        db, organization_id=user.organization_id, job_key=row.job_key,
        user_id=user.id, memory_stage=row.stage,
    )
    try:
        ai_memory_service.transition(db, row, body.status, actor=f"user:{user.id}", reason=body.reason)
    except ai_memory_service.InvalidMemoryTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return MemoryOut.model_validate(row)


@router.get("/memory", response_model=Page[MemoryOut])
def memory_items(job_key: str, kind: str | None = None, p: PaginationParams = Depends(), sort: SortParams = Depends(),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_memory_job_owner(db, organization_id=user.organization_id, job_key=job_key, user_id=user.id)
    rows, total = ai_memory_service.list_items(db, organization_id=user.organization_id, job_key=job_key, kind=kind,
                                               limit=p.limit, offset=p.offset, sort=sort, user_id=user.id)
    return Page[MemoryOut](items=[MemoryOut.model_validate(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


@router.get("/memory/semantic-backend")
def semantic_backend(user: User = Depends(get_current_user)) -> dict:
    h = walrus.health()
    return {"backend": "walrus", "status": h.status, "detail": h.detail, "canonical_store": "postgresql"}


# ---------------- discovery ----------------
class DiscoveryOut(_Out):
    id: UUID; name: str; canonical_name: str; proposed_types: list[str]; classification_basis: str; status: str
    official_url: str | None; api_url: str | None; documentation_url: str | None; discovery_source: str
    last_verified_at: datetime | None; verification_notes: str | None


@router.post("/discovery/import-seed")
def import_seed(user: User = Admin, db: Session = Depends(get_db)) -> dict:
    """Idempotent: imports the owner-supplied discovery list as DISCOVERED."""
    from sqlalchemy.dialects.postgresql import insert
    import uuid as _uuid
    n = 0
    for name, types in ENTRIES:
        n += db.execute(insert(AIDiscoveryEntry).values(
            id=_uuid.uuid4(), organization_id=user.organization_id, name=name, canonical_name=svc.canonical(name),
            proposed_types=types, classification_basis=BASIS, status="discovered", discovery_source=SOURCE,
        ).on_conflict_do_nothing(constraint="uq_ai_discovery_org_canonical").returning(AIDiscoveryEntry.id)).scalar_one_or_none() is not None
    db.commit()
    return {"received": len(ENTRIES), "inserted": n, "already_present": len(ENTRIES) - n}


@router.get("/discovery", response_model=Page[DiscoveryOut])
def list_discovery(p: PaginationParams = Depends(), sort: SortParams = Depends(), type: str | None = None, status_: str | None = Query(default=None, alias="status"),
                   search: str | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(AIDiscoveryEntry).where(AIDiscoveryEntry.organization_id == user.organization_id)
    if type:
        q = q.where(AIDiscoveryEntry.proposed_types.any(type))
    if status_:
        q = q.where(AIDiscoveryEntry.status == status_)
    if search:
        q = q.where(AIDiscoveryEntry.name.ilike(f"%{search}%"))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, AIDiscoveryEntry, sort, default_field="name", default_dir=SortDirection.ASC).limit(p.limit).offset(p.offset)).scalars().all()
    return Page[DiscoveryOut](items=[DiscoveryOut.model_validate(r) for r in rows], total=total, limit=p.limit, offset=p.offset)


class DiscoveryPatch(BaseModel):
    status: str
    official_url: str | None = None
    api_url: str | None = None
    documentation_url: str | None = None
    verification_notes: str = Field(min_length=3)


@router.patch("/discovery/{entry_id}", response_model=DiscoveryOut)
def verify_discovery(entry_id: UUID, body: DiscoveryPatch, user: User = Admin, db: Session = Depends(get_db)):
    """A human records verification evidence; nothing becomes ACTIVE automatically."""
    if body.status not in DISCOVERY_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown discovery status")
    for u in (body.official_url, body.api_url, body.documentation_url):
        _url_ok(u)
    e = svc.get_or_404(db, AIDiscoveryEntry, entry_id, user.organization_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(e, k, v)
    e.last_verified_at = datetime.now(timezone.utc)
    db.commit()
    return DiscoveryOut.model_validate(e)


# ---------------- knowledge keyword workspace ----------------
class KeywordIn(BaseModel):
    keyword: str = Field(min_length=1, max_length=500)
    type: str = "primary"
    intent: str | None = None
    source: str | None = None
    volume: int | None = Field(default=None, ge=0)
    country: str | None = None
    language: str | None = None
    notes: str | None = None
    priority: str | None = None


class KeywordOut(_Out):
    id: UUID; keyword: str; kind: str; intent: str | None; source: str | None; volume: int | None; country: str | None
    language: str | None; notes: str | None; priority: str | None; import_batch: str | None; raw: dict
    research_task_ids: list[str]; created_at: datetime


@kw_router.get("/{knowledge_object_id}/keywords", response_model=Page[KeywordOut])
def list_keywords(knowledge_object_id: UUID, p: PaginationParams = Depends(), sort: SortParams = Depends(), kind: str | None = None,
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    keyword_service._ko(db, user.organization_id, knowledge_object_id)
    q = select(KnowledgeKeyword).where(KnowledgeKeyword.organization_id == user.organization_id,
                                       KnowledgeKeyword.knowledge_object_id == knowledge_object_id)
    if kind:
        q = q.where(KnowledgeKeyword.kind == kind)
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(apply_sort(q, KnowledgeKeyword, sort, default_field="created_at", default_dir=SortDirection.ASC).limit(p.limit).offset(p.offset)).scalars().all()
    from app.models.research_task import ResearchTask
    from app.models.research_project import ResearchProject
    from app.security.chat_ownership import readable_research_project_clause
    ids = set()
    for row in rows:
        for value in row.research_task_ids or []:
            try:
                ids.add(UUID(value))
            except (ValueError, TypeError):
                pass  # malformed legacy references have no readable provenance
    shared = set(str(i) for i in db.scalars(select(ResearchTask.id).join(
        ResearchProject, ResearchProject.id == ResearchTask.research_project_id).where(
        ResearchTask.id.in_(ids), ResearchTask.organization_id == user.organization_id,
        ResearchProject.organization_id == user.organization_id,
        ResearchProject.privacy_state == "shared",
        readable_research_project_clause(user.id),
    ))) if ids else set()
    items = [KeywordOut.model_validate(r) for r in rows]
    for item in items:
        item.research_task_ids = [i for i in item.research_task_ids if i in shared]
    return Page[KeywordOut](items=items, total=total, limit=p.limit, offset=p.offset)


@kw_router.post("/{knowledge_object_id}/keywords", status_code=201)
def add_keywords(knowledge_object_id: UUID, body: list[KeywordIn], user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
                 db: Session = Depends(get_db)) -> dict:
    rows = [r.model_dump() for r in body]
    return keyword_service.import_rows(db, organization_id=user.organization_id, ko_id=knowledge_object_id, rows=rows, source="manual")


@kw_router.post("/{knowledge_object_id}/keywords/import", status_code=201)
async def import_keywords(knowledge_object_id: UUID, file: UploadFile = File(...), source: str = Form("upload"),
                          user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)), db: Session = Depends(get_db)) -> dict:
    data = await file.read(keyword_service.MAX_IMPORT_BYTES + 1)
    rows = keyword_service.rows_from_upload(file.filename or "", data)
    return keyword_service.import_rows(db, organization_id=user.organization_id, ko_id=knowledge_object_id, rows=rows, source=source[:120])


class SearchSourcesIn(BaseModel):
    keyword_ids: list[UUID] = Field(min_length=1, max_length=50)
    research_project_id: UUID | None = None


@kw_router.post("/{knowledge_object_id}/keywords/search-sources", status_code=201)
def search_sources(knowledge_object_id: UUID, body: SearchSourcesIn, user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
                   db: Session = Depends(get_db)) -> dict:
    return keyword_service.search_new_sources(db, organization_id=user.organization_id, ko_id=knowledge_object_id,
                                              keyword_ids=body.keyword_ids, actor_user_id=user.id,
                                              research_project_id=body.research_project_id)



# ---------------------------------------------------------------- live job progress (Server-Sent Events)
def stream_session_factory():
    """One short-lived session per poll (overridable in tests, which run inside one transaction)."""
    from app.db.session import SessionLocal
    return SessionLocal()


TERMINAL_JOB_STATES = ("completed", "completed_with_failures", "failed", "cancelled", "blocked")


@router.get("/jobs/{job_key}/events")
def job_events(job_key: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """text/event-stream of job progress snapshots until the job reaches a terminal state.
    Each poll opens its own short session (no connection held); the stream is tenant-scoped and ends
    after 10 minutes at most. Browsers read it with fetch() so the bearer header can be sent."""
    import json as _json
    import time as _time

    from fastapi.responses import StreamingResponse

    _job(db, user, job_key)                           # 404 for unknown / other-tenant jobs before streaming
    org_id = user.organization_id
    user_id = user.id

    def stream():
        last, started, beat = None, _time.monotonic(), _time.monotonic()
        while _time.monotonic() - started < 600:
            s = stream_session_factory()
            try:
                job = s.execute(select(AIJob).where(AIJob.organization_id == org_id, AIJob.job_key == job_key)).scalar_one_or_none()
                if job is None:
                    yield "event: error\ndata: {\"detail\": \"job no longer exists\"}\n\n"
                    return
                if job.stage == "chat" and job.created_by_user_id != user_id:
                    yield "event: error\ndata: {\"detail\": \"AI job not found\"}\n\n"
                    return
                view = _job_view(s, job)
                view["reviewed_sources"] = s.scalar(select(func.count(func.distinct(AIJobItem.source_id))).where(
                    AIJobItem.job_id == job.id, AIJobItem.status == "completed"))
                from app.models.ai_execution import AIExecution
                attempt = s.scalar(select(AIExecution).where(
                    AIExecution.organization_id == org_id, AIExecution.ai_job_id == job.id,
                    AIExecution.previous_execution_id.is_not(None)
                ).order_by(AIExecution.started_at.desc(), AIExecution.id.desc()).limit(1))
                if attempt:
                    prior = s.get(AIExecution, attempt.previous_execution_id)
                    if prior and prior.ai_job_id == job.id and prior.organization_id == org_id:
                        view["handover"] = {"id": str(attempt.id), "before": prior.model,
                                            "after": attempt.model, "reason": prior.stop_reason or attempt.attempt_reason}
            finally:
                s.close()
            payload = _json.dumps(view, default=str, sort_keys=True)
            if payload != last:
                last = payload
                yield f"event: progress\ndata: {payload}\n\n"
            if view.get("status") in TERMINAL_JOB_STATES:
                yield f"event: end\ndata: {_json.dumps({'status': view.get('status')})}\n\n"
                return
            if _time.monotonic() - beat > 15:
                beat = _time.monotonic()
                yield ": keep-alive\n\n"
            _time.sleep(1.0)
        yield "event: end\ndata: {\"status\": \"stream_timeout\"}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- memory export
@router.get("/memory/export")
def export_memory(job_key: str | None = None, user: User = Depends(require_roles(*ADMIN_ROLES)), db: Session = Depends(get_db)):
    """The tenant's shared AI working memory (every version), memory profiles and agent handoffs as one JSON
    document. Tenant-scoped; admin only; the export itself is audited."""
    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    from fastapi.responses import Response

    from app.models.agent_network import AgentHandoff
    from app.models.background_policy import MemoryProfile
    from app.services.audit import record_audit_log

    org = user.organization_id
    mem_q = select(AIWorkingMemory).where(AIWorkingMemory.organization_id == org,
                                             readable_memory_clause(user.id))
    if job_key:
        mem_q = mem_q.where(AIWorkingMemory.job_key == job_key)
    memory = db.execute(mem_q.order_by(AIWorkingMemory.job_key, AIWorkingMemory.kind, AIWorkingMemory.version)).scalars().all()
    profiles = db.execute(select(MemoryProfile).where(MemoryProfile.organization_id == org)).scalars().all()
    handoffs = db.execute(select(AgentHandoff).where(AgentHandoff.organization_id == org)).scalars().all()
    cols = lambda row: {c.name: getattr(row, c.key if hasattr(c, "key") else c.name) for c in row.__table__.columns}  # noqa: E731
    doc = {"format": "aiol-memory-export/1", "organization_id": str(org), "exported_at": _dt.now(_tz.utc).isoformat(),
           "canonical_store": "postgresql", "filter": {"job_key": job_key},
           "memory_profiles": [cols(p) for p in profiles],
           "working_memory": [{k: v for k, v in cols(m).items()} for m in memory],
           "agent_handoffs": [cols(h) for h in handoffs]}
    record_audit_log(db, organization_id=org, user_id=user.id, action="ai_memory.export", resource_type="organization",
                     resource_id=org, new_value={"items": len(memory), "job_key": job_key})
    db.commit()
    body = _json.dumps(doc, default=str, ensure_ascii=False, indent=1)
    name = f"memory-export-{_dt.now(_tz.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    return Response(body, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/knowledge/{knowledge_id}/execution-report")
def knowledge_execution_report(knowledge_id: UUID, user: User = Depends(get_current_user),
                               db: Session = Depends(get_db)):
    """Execution metadata for the caller's jobs. Only explicit source links are reported."""
    from app.models.ai_execution import AIExecution

    jobs = select(AIJob.id).where(AIJob.organization_id == user.organization_id,
                                  AIJob.created_by_user_id == user.id,
                                  AIJob.knowledge_object_id == knowledge_id,
                                  AIJob.chat_deleted_at.is_(None))
    executions = db.scalars(select(AIExecution).where(
        AIExecution.organization_id == user.organization_id, AIExecution.ai_job_id.in_(jobs)
    ).order_by(AIExecution.started_at, AIExecution.id)).all()
    by_id = {execution.id: execution for execution in executions}
    sources = {}
    item_sources = {}
    reviewed = set()
    for item in db.scalars(select(AIJobItem).where(AIJobItem.job_id.in_(jobs))):
        item_sources[(item.job_id, f"job-item:{item.id}")] = item.source_id
        if item.source_id is None:
            continue
        if item.status == "completed":
            reviewed.add(item.source_id)
        attempt = by_id.get(item.last_execution_id)
        while attempt and attempt.ai_job_id == item.job_id and attempt.id not in sources:
            sources[attempt.id] = item.source_id
            attempt = by_id.get(attempt.previous_execution_id)
    from app.models.source import Source
    from app.models.audit_log import AuditLog
    from app.models.knowledge_object import KnowledgeObject
    from app.models.knowledge_version import KnowledgeVersion
    from app.models.publication import Publication

    metadata = {s.id: s for s in db.scalars(select(Source).where(
        Source.organization_id == user.organization_id, Source.owner_user_id == user.id,
        Source.id.in_(set(item_sources.values()) - {None})))}
    events = []
    job_keys = select(AIJob.job_key).where(AIJob.id.in_(jobs))
    controls = db.scalars(select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id == user.organization_id,
        AIWorkingMemory.job_key.in_(job_keys), AIWorkingMemory.kind == "next_action",
        AIWorkingMemory.created_by == "user"))
    labels = {"pause": "درخواست مکث", "cancel": "درخواست لغو", "switch": "درخواست تغییر حساب"}
    for control in controls:
        action = control.content.get("action")
        if action in labels:
            events.append({"at": control.created_at, "action": labels[action],
                           "detail": str(control.content.get("account_id") or "")})
    for job in db.scalars(select(AIJob).where(AIJob.id.in_(jobs))):
        events.append({"at": job.created_at, "action": "ثبت سفارش پردازش دانش", "detail": job.task_type or job.stage or ""})
    checkpoints = db.scalars(select(AIWorkingMemory).where(
        AIWorkingMemory.organization_id == user.organization_id,
        AIWorkingMemory.job_key.in_(job_keys), AIWorkingMemory.kind == "processing_checkpoint"))
    for checkpoint in checkpoints:
        state = checkpoint.content.get("job_status")
        reason = checkpoint.content.get("failure_reason")
        if state == "blocked" or reason in ("user paused", "user cancelled"):
            events.append({"at": checkpoint.created_at,
                           "action": "توقف خودکار" if state == "blocked" else "توقف دستی",
                           "detail": reason or ""})
    for _, source_id, first_seen in db.execute(select(AIJobItem.job_id, AIJobItem.source_id, func.min(AIJobItem.created_at)).where(
            AIJobItem.job_id.in_(jobs), AIJobItem.source_id.is_not(None)).group_by(AIJobItem.job_id, AIJobItem.source_id)):
        label = metadata[source_id].title if source_id in metadata else str(source_id)
        events.append({"at": first_seen, "action": "منبع وارد صف بررسی شد", "detail": label})
    for ex in executions:
        prior = by_id.get(ex.previous_execution_id)
        if prior and prior.ai_job_id == ex.ai_job_id and (
                prior.provider, prior.model, prior.provider_account_id) != (
                ex.provider, ex.model, ex.provider_account_id):
            events.append({"at": ex.started_at, "action": "تغییر مسیر اجرا",
                           "detail": f"{prior.provider} / {prior.model} → {ex.provider} / {ex.model}"})
        detail = f"{ex.provider} / {ex.model}"
        events.append({"at": ex.started_at, "action": "شروع اجرا", "detail": detail})
        if ex.completed_at:
            events.append({"at": ex.completed_at, "action": "پایان اجرا",
                           "detail": f"{detail} · {ex.stop_reason or ex.status}"})
    owned = db.scalar(select(KnowledgeObject.id).where(KnowledgeObject.id == knowledge_id,
        KnowledgeObject.organization_id == user.organization_id, KnowledgeObject.owner_user_id == user.id))
    if owned:
        for model, label, number in ((KnowledgeVersion, "نسخهٔ دانش", "version"),
                                     (Publication, "نسخهٔ انتشار", "publication_version")):
            for entry in db.scalars(select(model).where(model.organization_id == user.organization_id,
                                                       model.knowledge_object_id == knowledge_id)):
                events.append({"at": entry.created_at, "action": label, "detail": str(getattr(entry, number))})
        for entry in db.scalars(select(AuditLog).where(AuditLog.organization_id == user.organization_id,
                AuditLog.resource_id == knowledge_id, AuditLog.resource_type.in_(["knowledge", "knowledge_object"]))):
            source_key = (entry.new_value or {}).get("source_id") if entry.action.startswith("evidence_link.") else None
            label = {"source_list.add": "افزودن منبع به فهرست", "source_list.remove": "حذف منبع از فهرست"}.get(entry.action, entry.action)
            detail = str(source_key or "")
            if entry.action in ("source_list.add", "source_list.remove"):
                snapshot = entry.new_value or {}
                detail = f"{snapshot.get('title') or ''} · {snapshot.get('source_id') or ''}"
            events.append({"at": entry.created_at, "action": label, "detail": detail})
    rows = []
    for ex in executions:
        source = item_sources.get((ex.ai_job_id, ex.prompt_reference), sources.get(ex.id))
        from decimal import Decimal, ROUND_CEILING
        token_cost = ex.actual_provider_cost if ex.actual_provider_cost is not None else ex.estimated_provider_cost
        paid_quote = ((token_cost * Decimal("1.03") * 100).to_integral_value(rounding=ROUND_CEILING) / 100
                      if token_cost is not None else None)
        rows.append({"paid_token_quote": str(paid_quote) if paid_quote is not None else None,
                     "paid_quote_basis": "provider_reported" if ex.actual_provider_cost is not None
                     else "token_estimate" if ex.estimated_provider_cost is not None else None,
                     "quote_currency": ex.currency, "execution_id": ex.id, "previous_execution_id": ex.previous_execution_id,
                     "stage": ex.stage, "operation": ex.operation_type, "completed_at": ex.completed_at,
                     "account_id": ex.provider_account_id, "attempt_reason": ex.attempt_reason,
                     "provider": ex.provider, "model": ex.model, "status": ex.status,
                     "source_id": source, "source_title": metadata[source].title if source in metadata else None,
                     "source_url": metadata[source].url if source in metadata else None, "input_tokens": ex.input_tokens,
                     "output_tokens": ex.output_tokens, "total_tokens": ex.total_tokens,
                     "reason": ex.stop_reason or ex.attempt_reason, "started_at": ex.started_at})
    return {"executions": rows, "events": sorted(events, key=lambda event: event["at"]), "reviewed_sources": len(reviewed)}
