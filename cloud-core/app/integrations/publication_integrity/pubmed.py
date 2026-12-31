"""PubMed publication-status adapter (NCBI E-utilities esummary).

PubMed lists publication types such as "Retracted Publication" and
"Retraction of Publication". An unreachable API is reported unavailable, never
as "not retracted".
"""
from __future__ import annotations

import httpx

from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.integrations.publication_integrity.base import ProviderOutcome, VerificationQuery

ENDPOINT = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
_RETRACTED = {"retracted publication", "retraction of publication"}
_CONCERN = {"expression of concern"}


def classify_pubmed_summary(summary: dict, *, provider: str = "pubmed") -> ProviderOutcome:
    """Pure classification of one PubMed esummary record (no network)."""
    pub_types = [str(t).strip().lower() for t in (summary.get("pubtype") or [])]
    if not any(pub_types):
        return ProviderOutcome(provider=provider, available=True, status=S.STATUS_UNKNOWN,
                               notes="missing_publication_types")
    if any(t in _RETRACTED for t in pub_types):
        return ProviderOutcome(provider=provider, available=True, status=S.RETRACTED,
                               supporting_evidence={"pub_types": pub_types})
    if any(t in _CONCERN for t in pub_types):
        return ProviderOutcome(provider=provider, available=True, status=S.EXPRESSION_OF_CONCERN,
                               supporting_evidence={"pub_types": pub_types})
    return ProviderOutcome(provider=provider, available=True, status=S.NOT_RETRACTED,
                           supporting_evidence={"pub_types": pub_types})


class PubMedProvider:
    name = "pubmed"

    def __init__(self, *, timeout_seconds: float = 20.0) -> None:
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)

    def verify(self, query: VerificationQuery) -> ProviderOutcome:
        if not query.pmid:
            return ProviderOutcome(provider=self.name, available=False, status=S.STATUS_UNKNOWN,
                                   notes="no_pmid")
        try:
            response = httpx.get(ENDPOINT, params={"db": "pubmed", "id": query.pmid, "retmode": "json"},
                                 timeout=self._timeout)
            response.raise_for_status()
            summary = (response.json().get("result") or {}).get(query.pmid)
        except Exception as exc:  # noqa: BLE001
            return ProviderOutcome(provider=self.name, available=False, status=S.STATUS_UNKNOWN,
                                   notes=f"provider_unavailable: {type(exc).__name__}")
        if not summary:
            return ProviderOutcome(provider=self.name, available=True, status=S.STATUS_UNKNOWN,
                                   notes="no_matching_record")
        return classify_pubmed_summary(summary, provider=self.name)
