"""Europe PMC publication-status adapter.

Europe PMC exposes ``pubTypeList.pubType`` values such as
"Retracted Publication", "Retraction of Publication" and "Expression of Concern".
"""
from __future__ import annotations

import httpx

from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.integrations.publication_integrity.base import ProviderOutcome, VerificationQuery

ENDPOINT = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
_RETRACTED = {"retracted publication", "retraction of publication"}
_CONCERN = {"expression of concern"}
_CORRECTED = {"corrected and republished article"}


def classify_europepmc_record(record: dict, *, provider: str = "europe_pmc") -> ProviderOutcome:
    """Pure classification of one Europe PMC record (no network)."""
    pub_types = (((record.get("pubTypeList") or {}).get("pubType")) or [])
    lowered = [str(t).strip().lower() for t in pub_types]
    if not any(lowered):
        return ProviderOutcome(provider=provider, available=True, status=S.STATUS_UNKNOWN,
                               notes="missing_publication_types")
    if any(t in _RETRACTED for t in lowered):
        links = (record.get("commentCorrectionList") or {}).get("commentCorrection") or []
        notice_id = next(
            (link["id"] for link in links if isinstance(link, dict) and link.get("source") == "MED"
             and link.get("type", "").lower() == "retraction in" and str(link.get("id", "")).isascii()
             and str(link.get("id", "")).isdigit()),
            None,
        )
        return ProviderOutcome(provider=provider, available=True, status=S.RETRACTED,
                               supporting_evidence={"pub_types": lowered},
                               retraction_notice_url=f"https://pubmed.ncbi.nlm.nih.gov/{notice_id}/" if notice_id else None)
    if any(t in _CONCERN for t in lowered):
        return ProviderOutcome(provider=provider, available=True, status=S.EXPRESSION_OF_CONCERN,
                               supporting_evidence={"pub_types": lowered})
    if any(t in _CORRECTED for t in lowered):
        return ProviderOutcome(provider=provider, available=True, status=S.CORRECTED,
                               supporting_evidence={"pub_types": lowered})
    return ProviderOutcome(provider=provider, available=True, status=S.NOT_RETRACTED,
                           supporting_evidence={"pub_types": lowered})


class EuropePmcProvider:
    name = "europe_pmc"

    def __init__(self, *, timeout_seconds: float = 20.0) -> None:
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)

    def verify(self, query: VerificationQuery) -> ProviderOutcome:
        term = None
        if query.pmid:
            term = f"EXT_ID:{query.pmid} AND SRC:MED"
        elif query.doi:
            term = f'DOI:"{query.doi}"'
        if not term:
            return ProviderOutcome(provider=self.name, available=False, status=S.STATUS_UNKNOWN,
                                   notes="no_identifier")
        try:
            response = httpx.get(ENDPOINT, params={"query": term, "format": "json", "pageSize": 1, "resultType": "core"},
                                 timeout=self._timeout)
            response.raise_for_status()
            results = (response.json().get("resultList") or {}).get("result") or []
        except Exception as exc:  # noqa: BLE001
            return ProviderOutcome(provider=self.name, available=False, status=S.STATUS_UNKNOWN,
                                   notes=f"provider_unavailable: {type(exc).__name__}")
        record = results[0] if results else None
        if record and query.pmid:
            if record.get("source") != "MED" or record.get("id") != query.pmid:
                record = None
        if not record:
            return ProviderOutcome(provider=self.name, available=True, status=S.STATUS_UNKNOWN,
                                   notes="no_matching_record")
        return classify_europepmc_record(record, provider=self.name)
