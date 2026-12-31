"""Section 16: adaptive model escalation engine.

Escalates a task to a more capable *authorized* model when justified (repeated invalid outputs,
reasoning failures, failed validation, unsupported required capabilities, high-risk scientific
synthesis, complex coding/debugging, persistent provider failures).

* The tenant's escalation policy is configurable policy data (``ai_escalation_policies.rules``).
* Every policy entry is resolved against the verified model registry (section 14) — a historical
  model name that is no longer registered is skipped, never assumed to exist.
* Every escalation explains its reason and records the previous model and the selected model
  (``ai_escalation_events``); the job's completed state, inputs and checkpoints are untouched.
* Permissions and billing are checked: a free/authorized model is never silently switched to an
  unauthorized paid model (``allow_paid_escalation`` must be true, and any cost cap is respected).
* Escalation loops are prevented: a per-job escalation limit plus a rule that never re-selects a
  model already attempted for the same job.
* ``evaluate`` is a dry run: it explains the proposed escalation without executing a model.
"""
from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.ai_center import (
    ESCALATION_TRIGGERS,
    AIEscalationEvent,
    AIEscalationPolicy,
    AIModel,
    AIProvider,
    AIProviderAccount,
    AIRoutingStep,
)
from app.services.ai_center_service import adapter_class

_TRIGGER_REASONS = {
    "invalid_output": "repeated invalid model outputs",
    "reasoning_failure": "repeated reasoning failures",
    "validation_failed": "output failed validation",
    "unsupported_capability": "required capability is not supported by the current model",
    "high_risk_scientific_synthesis": "high-risk scientific synthesis needs a more capable model",
    "complex_coding": "complex coding or debugging requires a stronger model",
    "provider_failure": "persistent provider failures",
}


def _resolve_entry(db: Session, organization_id: UUID, entry: dict) -> dict:
    """Resolve one policy entry against the verified model registry."""
    name = (entry.get("model") or "").strip()
    if not name:
        return {"resolved": False, "reason": "policy entry has no model"}
    model = db.execute(select(AIModel).where(
        AIModel.organization_id == organization_id,
        or_(AIModel.name == name, AIModel.model_identifier == name))).scalars().first()
    if model is None:
        return {"resolved": False, "reason": f"model '{name}' is not in the verified model registry"}
    if model.approval_status == "rejected":
        return {"resolved": False, "reason": f"model '{name}' is rejected by the administrator"}
    if model.availability == "unavailable":
        return {"resolved": False, "reason": f"model '{name}' is unavailable"}
    account = None
    if entry.get("account_id"):
        try:
            account = db.get(AIProviderAccount, UUID(str(entry["account_id"])))
        except (ValueError, TypeError):
            account = None
        if account is not None and (account.organization_id != organization_id
                                    or account.provider_id != model.provider_id):
            account = None
    if account is None:
        account = db.execute(select(AIProviderAccount).where(
            AIProviderAccount.organization_id == organization_id,
            AIProviderAccount.provider_id == model.provider_id,
            AIProviderAccount.enabled.is_(True)).order_by(AIProviderAccount.created_at)).scalars().first()
    if account is None:
        return {"resolved": False, "reason": f"no enabled account for the provider of model '{name}'"}
    provider = db.get(AIProvider, account.provider_id)
    return {"resolved": True, "model": model, "account": account, "provider": provider}


def _permission_block(account: AIProviderAccount, provider: AIProvider, forbidden: set | None) -> str | None:
    if forbidden and account.id in forbidden:
        return "account is not allowed by the tenant's background policy"
    if not account.enabled:
        return "account disabled"
    if not account.credential_ciphertext:
        return "no credential stored"
    if provider is None or adapter_class(provider.adapter_key) is None:
        return "no adapter implemented for the provider"
    if account.health_status in ("auth_failed", "disconnected"):
        return f"account health is {account.health_status}"
    return None


def _paid_state(model: AIModel) -> str:
    """'free' | 'paid' | 'unknown' from the registered (verified) published pricing."""
    if model.input_price_per_million is None and model.output_price_per_million is None:
        return "unknown"
    if Decimal(model.input_price_per_million or 0) > 0 or Decimal(model.output_price_per_million or 0) > 0:
        return "paid"
    return "free"


def _escalation_count(db: Session, organization_id: UUID, job_key: str | None) -> int:
    if not job_key:
        return 0
    return int(db.execute(select(func.count()).select_from(AIEscalationEvent).where(
        AIEscalationEvent.organization_id == organization_id,
        AIEscalationEvent.job_key == job_key)).scalar_one())


def evaluate(db: Session, *, organization_id: UUID, policy: AIEscalationPolicy, trigger: str,
             previous_model: str | None = None, previous_account_id: UUID | None = None,
             job_key: str | None = None, job_cost_so_far: Decimal | None = None,
             forbidden: set | None = None, attempted_models: set | None = None) -> dict:
    """Dry run: explain the proposed escalation without executing or recording anything."""
    if trigger not in ESCALATION_TRIGGERS:
        raise ValueError(f"unknown escalation trigger: {trigger}")
    base = {"trigger": trigger, "previous_model": previous_model,
            "previous_account_id": str(previous_account_id) if previous_account_id else None,
            "job_key": job_key, "skipped": []}
    if not policy.enabled:
        return {**base, "should_escalate": False, "reason": "escalation policy is disabled"}
    index = _escalation_count(db, organization_id, job_key)
    if index >= policy.max_escalations:
        return {**base, "should_escalate": False,
                "reason": f"escalation limit reached ({index}/{policy.max_escalations}); loop prevention"}
    rules = [r for r in (policy.rules or []) if isinstance(r, dict) and r.get("trigger") == trigger]
    if not rules:
        return {**base, "should_escalate": False, "reason": f"no escalation rule for trigger '{trigger}'"}
    attempted = set(attempted_models or ())
    if previous_model:
        attempted.add(previous_model)
    skipped: list[dict] = []
    for rule in rules:
        res = _resolve_entry(db, organization_id, rule)
        if not res["resolved"]:
            skipped.append({"rule": rule, "reason": res["reason"]})
            continue
        model, account, provider = res["model"], res["account"], res["provider"]
        if model.name == previous_model and (previous_account_id is None or account.id == previous_account_id):
            skipped.append({"rule": rule, "reason": "rule selects the model that just failed"})
            continue
        if model.name in attempted:
            skipped.append({"rule": rule, "reason": f"model '{model.name}' was already attempted for this job"})
            continue
        block = _permission_block(account, provider, forbidden)
        if block:
            skipped.append({"rule": rule, "reason": block})
            continue
        paid = _paid_state(model)
        if paid in ("paid", "unknown") and not policy.allow_paid_escalation:
            skipped.append({"rule": rule,
                            "reason": ("paid escalation is not authorized by the policy "
                                       f"(target price state: {paid}); never silently switch to an unauthorized paid model")})
            continue
        if policy.max_cost_per_job is not None and job_cost_so_far is not None \
                and Decimal(str(job_cost_so_far)) >= Decimal(str(policy.max_cost_per_job)):
            skipped.append({"rule": rule, "reason": "escalation cost cap reached"})
            continue
        reason = (rule.get("reason") or _TRIGGER_REASONS.get(trigger, trigger)).strip()
        return {**base, "should_escalate": True,
                "reason": reason,
                "selected_model": model.name,
                "selected_model_id": str(model.id),
                "selected_account_id": str(account.id),
                "selected_provider_id": str(provider.id),
                "escalation_index": index + 1,
                "max_escalations": policy.max_escalations,
                "paid_state": paid,
                "skipped": skipped,
                "explanation": (f"escalating from '{previous_model}' to '{model.name}' because {reason} "
                                f"(trigger: {trigger}; escalation {index + 1}/{policy.max_escalations})")}
    return {**base, "should_escalate": False, "skipped": skipped,
            "reason": "no escalation rule could be resolved against the verified model registry"}


def record(db: Session, *, organization_id: UUID, policy: AIEscalationPolicy, result: dict,
           job_key: str | None = None, previous_model: str | None = None,
           previous_account_id: UUID | None = None, commit: bool = True) -> AIEscalationEvent:
    """Persist a recorded escalation (previous model, selected model, reason)."""
    row = AIEscalationEvent(
        organization_id=organization_id, policy_id=policy.id, job_key=job_key,
        trigger=result["trigger"], reason=result.get("reason") or "",
        previous_model=previous_model, previous_account_id=previous_account_id,
        selected_model=result.get("selected_model"),
        selected_account_id=UUID(result["selected_account_id"]) if result.get("selected_account_id") else None,
        escalation_index=int(result.get("escalation_index") or 1),
        detail={"explanation": result.get("explanation"), "skipped": result.get("skipped", []),
                "paid_state": result.get("paid_state"), "max_escalations": result.get("max_escalations")},
    )
    db.add(row)
    if commit:
        db.commit()
    return row


def build_candidate(db: Session, *, organization_id: UUID, policy, result: dict):
    """Turn a positive evaluation into a routing Candidate (transient step, never persisted)."""
    from app.services.ai_routing_service import Candidate

    account = db.get(AIProviderAccount, UUID(result["selected_account_id"]))
    provider = db.get(AIProvider, account.provider_id)
    step = AIRoutingStep(organization_id=organization_id, policy_id=policy.id, position=999,
                         account_id=account.id, model=result["selected_model"])
    return Candidate(step=step, account=account, provider=provider, verdict="chosen",
                     reason=f"escalated ({result['trigger']}): {result.get('reason')}")


def escalation_policy_for(db: Session, organization_id: UUID, routing_policy) -> AIEscalationPolicy | None:
    """The escalation policy a routing policy names (section 16), if any."""
    pid = getattr(routing_policy, "escalation_policy_id", None)
    if pid is None:
        return None
    pol = db.get(AIEscalationPolicy, pid)
    if pol is None or pol.organization_id != organization_id:
        return None
    return pol


def list_events(db: Session, *, organization_id: UUID, job_key: str | None = None, limit: int = 100):
    q = select(AIEscalationEvent).where(AIEscalationEvent.organization_id == organization_id)
    if job_key:
        q = q.where(AIEscalationEvent.job_key == job_key)
    return db.execute(q.order_by(AIEscalationEvent.created_at.desc()).limit(limit)).scalars().all()
