"""Combine multiple provider outcomes into one publication-integrity decision.

Conservative rules (section 20.3 / 20.10):
* An unavailable provider is never treated as "not retracted".
* A retraction-family signal from any available provider wins over a
  "not retracted" from another provider (retraction is the safe default).
* Conflicting non-retracted statuses are routed to manual review, not guessed.
"""
from __future__ import annotations

from app.models.publication_integrity import PublicationIntegrityStatus as S, is_retracted
from app.integrations.publication_integrity.base import ProviderOutcome

_SEVERITY = {S.RETRACTED: 3, S.PARTIALLY_RETRACTED: 2, S.WITHDRAWN: 1}


def aggregate(outcomes: list[ProviderOutcome]) -> ProviderOutcome:
    """Return one combined outcome. ``provider`` is set to ``aggregate``."""
    available = [o for o in outcomes if o.available]
    evidence = {o.provider: {"status": o.status.value, "notes": o.notes} for o in outcomes}
    if not available:
        return ProviderOutcome(provider="aggregate", available=False, status=S.VERIFICATION_FAILED,
                               supporting_evidence=evidence, notes="no_provider_available")

    retracted = [o for o in available if is_retracted(o.status)]
    if retracted:
        best = max(retracted, key=lambda o: _SEVERITY.get(o.status, 0))
        conflict = any(o.status is S.NOT_RETRACTED for o in available)
        return ProviderOutcome(
            provider="aggregate", available=True, status=best.status,
            supporting_evidence={**evidence, "conflict": conflict},
            retraction_notice_url=best.retraction_notice_url,
            retraction_reason=best.retraction_reason,
            retraction_date=best.retraction_date,
        )

    statuses = {o.status for o in available}
    if statuses == {S.NOT_RETRACTED}:
        return ProviderOutcome(provider="aggregate", available=True, status=S.NOT_RETRACTED,
                               supporting_evidence=evidence)
    if len(statuses) == 1:
        only = next(iter(statuses))
        return ProviderOutcome(provider="aggregate", available=True, status=only,
                               supporting_evidence=evidence)
    return ProviderOutcome(provider="aggregate", available=True, status=S.MANUAL_REVIEW_REQUIRED,
                           supporting_evidence=evidence, notes="conflicting_provider_status")