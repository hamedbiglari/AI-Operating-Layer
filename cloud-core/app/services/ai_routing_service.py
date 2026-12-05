"""
Routing engine (REQ-AIC-003, ADR-089). Six modes, one explainable decision.

    manual_single   exactly one step; never falls back.
    manual_chain    user order; advances only when the current resource STOPS
                    (runtime exclusion) — no proactive skipping on health.
    stage_manual    the steps configured for the requested stage, in order.
    auto_pool       system picks among eligible steps: healthiest, fewest
                    recent failures, cheapest configured price, least recently used.
    priority_pool   user order, but ineligible resources (unhealthy, quota,
                    rate-limited, spend limit, capability mismatch) are skipped
                    up front.
    hybrid          stage-specific manual rules first (eligibility-filtered),
                    then the rest of the pool ranked as auto_pool.

Every candidate appears in the explanation with a verdict and reason, and the
decision is persisted (ai_routing_decisions) — never opaque.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.ai.pricing import ConfiguredPricing
from app.models.ai_center import AIModel, AIProvider, AIProviderAccount, AIRoutingDecision, AIRoutingPolicy, AIRoutingStep
from app.models.ai_execution import AIExecution
from app.services.ai_center_service import adapter_class

HEALTH_RANK = {"healthy": 0, "unknown": 1, "degraded": 2}


@dataclass
class Candidate:
    step: AIRoutingStep
    account: AIProviderAccount
    provider: AIProvider
    verdict: str = "eligible"
    reason: str = ""
    average_latency_ms: float | None = None
    success_rate: float | None = None


@dataclass
class Decision:
    chosen: Candidate | None
    explanation: list[dict] = field(default_factory=list)
    stop_reason: str | None = None     # set when nothing can run
    decision_id: UUID | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _month_spend(db: Session, account: AIProviderAccount, *, currency: str | None = None) -> Decimal:
    start = _now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    no_charge_stops = ("RATE_LIMIT", "QUOTA_EXHAUSTED", "AUTHENTICATION_FAILED")
    unreported_terminal_usage = and_(
        AIExecution.status != "running",
        AIExecution.estimated_provider_cost.is_(None),
        AIExecution.actual_provider_cost.is_(None),
        or_(AIExecution.stop_reason.is_(None), AIExecution.stop_reason.not_in(no_charge_stops)),
    )
    reserved = case(
        (AIExecution.status == "running", AIExecution.account_spend_hold),
        (unreported_terminal_usage, AIExecution.account_spend_hold),
        else_=0,
    )
    total = (func.coalesce(func.sum(func.coalesce(
        AIExecution.actual_provider_cost, AIExecution.estimated_provider_cost)), 0)
             + func.coalesce(func.sum(reserved), 0))
    q = select(total).where(
        AIExecution.organization_id == account.organization_id, AIExecution.provider_account_id == account.id,
        AIExecution.started_at >= start)
    if currency:
        q = q.where(func.upper(AIExecution.currency) == currency.upper())
    return Decimal(db.execute(q).scalar_one() or 0)


def _hard_blocks(db: Session, c: Candidate, excluded: set, forbidden: set | None = None) -> str | None:
    """Reasons no mode may ignore."""
    if forbidden and c.account.id in forbidden:
        return "not allowed for background processing by the tenant's policy (connected is not enabled)"
    if c.account.id in excluded:
        return "stopped earlier in this job"
    if not c.account.enabled:
        return "account disabled"
    if not c.account.credential_ciphertext:
        return "no credential stored"
    if adapter_class(c.provider.adapter_key) is None:
        return f"no adapter implemented for provider '{c.provider.name}'"
    if c.account.spend_limit is not None:
        currency = c.account.spend_limit_currency or "USD"
        if _month_spend(db, c.account, currency=currency) >= Decimal(str(c.account.spend_limit)):
            return "monthly spend limit reached"
    return None


def _soft_blocks(db: Session, c: Candidate, capability: str | None) -> str | None:
    """Eligibility filters used by the automatic / priority / hybrid modes."""
    a = c.account
    if a.health_status in ("auth_failed", "disconnected"):
        return f"health is {a.health_status}"
    if a.unavailable_until and a.unavailable_until > _now():
        return f"{a.health_status} until {a.unavailable_until.isoformat(timespec='seconds')}"
    need = capability or c.step.required_capability
    if need:
        model = db.execute(select(AIModel).where(AIModel.organization_id == a.organization_id,
                                                 AIModel.provider_id == c.provider.id, AIModel.name == c.step.model)).scalar_one_or_none()
        if model is None:
            return f"capability '{need}' unknown: model '{c.step.model}' is not registered"
        if need not in (model.capabilities or []):
            return f"model '{c.step.model}' lacks capability '{need}'"
    return None


def request_fit(db: Session, c: Candidate, *, input_tokens: int, output_tokens: int) -> str | None:
    """ADR-136: why this request cannot fit the candidate's registered model limits, or None.

    Unknown limits (model not registered, or column NULL) block nothing: the provider remains the authority.
    `context window = available input` is never assumed: without max_input_tokens the input room is the
    window minus the reserved output."""
    m = db.execute(select(AIModel).where(AIModel.organization_id == c.account.organization_id,
                                         AIModel.provider_id == c.provider.id, AIModel.name == c.step.model)
                   ).scalar_one_or_none()
    if m is None:
        return None
    if m.max_output_tokens is not None and output_tokens > m.max_output_tokens:
        return (f"OUTPUT_EXCEEDS_MODEL_LIMIT: {output_tokens} output tokens reserved, model '{m.name}' allows "
                f"{m.max_output_tokens}")
    room = [x for x in (m.max_input_tokens,
                        m.context_window - output_tokens if m.context_window is not None else None) if x is not None]
    if room and input_tokens > min(room):
        return (f"CONTEXT_OVERFLOW: ~{input_tokens} input tokens, model '{m.name}' has room for {max(min(room), 0)} "
                f"after reserving {output_tokens} for output; split the item")
    return None


def _price_key(c: Candidate) -> Decimal:
    price = ConfiguredPricing().price(c.provider.adapter_key or c.provider.canonical_name, c.step.model)
    return (price.input_per_mtok + price.output_per_mtok) if price else Decimal("Infinity")


def _pool_rank(c: Candidate, speed_mode: str = "balanced"):  # noqa: ANN202
    last = c.account.last_used_at.timestamp() if c.account.last_used_at else 0
    health = HEALTH_RANK.get(c.account.health_status, 3)
    tail = (health, c.account.failure_count, _price_key(c), last, c.step.position)
    if speed_mode == "fast":
        latency = c.average_latency_ms if c.average_latency_ms is not None else float("inf")
        return (c.average_latency_ms is None, latency, *tail)
    if speed_mode == "quality":
        return (c.success_rate is None, -(c.success_rate or 0.0), *tail)
    return tail


def _performance_metrics(db: Session, organization_id: UUID, steps: list[AIRoutingStep]) -> dict:
    """Recent per-account/model success and latency, used only for automatic ranking."""
    account_ids = {step.account_id for step in steps}
    if not account_ids:
        return {}
    since = _now() - timedelta(days=30)
    rows = db.execute(select(
        AIExecution.provider_account_id, AIExecution.model,
        func.count(AIExecution.id),
        func.sum(case((AIExecution.status == "succeeded", 1), else_=0)),
        func.avg(case((AIExecution.status == "succeeded", AIExecution.duration_ms), else_=None)),
    ).where(
        AIExecution.organization_id == organization_id,
        AIExecution.provider_account_id.in_(account_ids),
        AIExecution.started_at >= since,
    ).group_by(AIExecution.provider_account_id, AIExecution.model)).all()
    metrics = {}
    for account_id, model, total, successes, avg_latency in rows:
        metrics[(account_id, model)] = {
            "success_rate": float(successes / total) if total else None,
            "average_latency_ms": float(avg_latency) if avg_latency is not None else None,
        }
    return metrics


def decide(db: Session, *, organization_id: UUID, policy: AIRoutingPolicy, stage: str | None = None,
           capability: str | None = None, excluded: set | None = None, job_key: str | None = None,
           job_cost_so_far: Decimal | None = None, trigger: str = "initial", persist: bool = True,
           forbidden: set | None = None) -> Decision:
    excluded = excluded or set()
    steps = db.execute(select(AIRoutingStep).where(AIRoutingStep.organization_id == organization_id,
                                                   AIRoutingStep.policy_id == policy.id,
                                                   AIRoutingStep.owner_user_id == policy.owner_user_id)
                       .order_by(AIRoutingStep.position)).scalars().all()
    cands = []
    for s in steps:
        a = db.get(AIProviderAccount, s.account_id)
        cands.append(Candidate(step=s, account=a, provider=db.get(AIProvider, a.provider_id)))
    mode = policy.mode
    if mode in ("auto_pool", "hybrid"):
        metrics = _performance_metrics(db, organization_id, steps)
        for candidate in cands:
            candidate.__dict__.update(metrics.get((candidate.account.id, candidate.step.model), {}))
    decision = Decision(chosen=None)

    if policy.max_cost_per_job is not None and job_cost_so_far is not None and job_cost_so_far >= Decimal(str(policy.max_cost_per_job)):
        decision.stop_reason = "SPEND_LIMIT"
        for c in cands:
            c.verdict, c.reason = "skipped", "job cost limit reached"
    else:
        if mode == "manual_single":
            pool = cands[:1]
            for c in cands[1:]:
                c.verdict, c.reason = "not_considered", "manual single uses only the first step"
        elif mode == "stage_manual":
            pool = [c for c in cands if c.step.stage == stage]
            for c in cands:
                if c.step.stage != stage:
                    c.verdict, c.reason = "not_considered", f"configured for stage '{c.step.stage}'"
        else:
            pool = list(cands)

        use_soft = mode in ("auto_pool", "priority_pool", "hybrid")
        eligible = []
        for c in pool:
            reason = _hard_blocks(db, c, excluded, forbidden) or (_soft_blocks(db, c, capability) if use_soft else None)
            if reason:
                c.verdict, c.reason = "skipped", reason
            else:
                eligible.append(c)

        if mode == "auto_pool":
            eligible.sort(key=lambda c: _pool_rank(c, policy.speed_mode))
        elif mode == "hybrid":
            staged = [c for c in eligible if c.step.stage and c.step.stage == stage]
            rest = sorted([c for c in eligible if c not in staged and not (c.step.stage and c.step.stage != stage)],
                          key=lambda c: _pool_rank(c, policy.speed_mode))
            for c in eligible:
                if c not in staged and c not in rest:
                    c.verdict, c.reason = "not_considered", f"manual rule for stage '{c.step.stage}'"
            eligible = staged + rest

        if eligible:
            decision.chosen = eligible[0]
            eligible[0].verdict = "chosen"
            eligible[0].reason = {
                "manual_single": "the single configured resource",
                "manual_chain": "first resource in your order that has not stopped",
                "stage_manual": f"configured for stage '{stage}'",
                "auto_pool": ("best recent latency, then health and cost" if policy.speed_mode == "fast" else
                              "best recent success rate, then health and cost" if policy.speed_mode == "quality" else
                              "health, recent failures, price, least recently used"),
                "priority_pool": "highest priority resource that passed every eligibility check",
                "hybrid": (f"stage rule for '{stage}'" if eligible[0].step.stage == stage else "best ranked in the pool after stage rules"),
            }[mode]
            for c in eligible[1:]:
                c.verdict, c.reason = "standby", "eligible, lower in order"
        else:
            decision.stop_reason = ("SPEND_LIMIT" if any(c.reason == "monthly spend limit reached" for c in pool)
                                    else "PROVIDER_UNAVAILABLE" if pool else "UNKNOWN")

    decision.explanation = [{"position": c.step.position, "stage": c.step.stage, "account_id": str(c.account.id),
                             "account": c.account.label, "provider": c.provider.name, "model": c.step.model,
                             "verdict": c.verdict, "reason": c.reason} for c in cands]
    if persist:
        row = AIRoutingDecision(organization_id=organization_id, policy_id=policy.id, job_key=job_key, stage=stage, mode=mode,
                                chosen_account_id=decision.chosen.account.id if decision.chosen else None,
                                chosen_model=decision.chosen.step.model if decision.chosen else None,
                                trigger=trigger, explanation=decision.explanation)
        db.add(row)
        db.commit()
        decision.decision_id = row.id
    return decision
