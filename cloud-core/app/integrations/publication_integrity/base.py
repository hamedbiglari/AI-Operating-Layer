"""Provider contract for scientific publication integrity verification (section 20.3).

A provider answers one question: "is this publication formally retracted, or
otherwise flagged by an authoritative source?" Providers never invent a status:
an unreachable provider is ``available=False`` and never silently reads as
"not retracted".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from app.models.publication_integrity import PublicationIntegrityStatus


@dataclass(frozen=True)
class VerificationQuery:
    """Bibliographic identifiers/metadata used to resolve a publication."""

    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    title: str | None = None
    authors: tuple[str, ...] = ()
    journal: str | None = None
    publication_date: str | None = None

    def has_identifier(self) -> bool:
        return bool(self.doi or self.pmid or self.pmcid)


@dataclass(frozen=True)
class ProviderOutcome:
    """One provider's answer, with provenance and any retraction details."""

    provider: str
    available: bool
    status: PublicationIntegrityStatus
    matching_confidence: float | None = None
    supporting_evidence: dict = field(default_factory=dict)
    retraction_notice_url: str | None = None
    retraction_reason: str | None = None
    retraction_date: date | None = None
    notes: str | None = None


class PublicationIntegrityProvider(Protocol):
    name: str

    def verify(self, query: VerificationQuery) -> ProviderOutcome:  # pragma: no cover - protocol
        ...