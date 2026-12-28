"""Crossref publication-status adapter.

Crossref exposes update relations on a work record: ``updated-by`` (on the
original article, listing notices that update it) and ``update-to`` (on a
notice, pointing at the article it updates). We read the notice ``type`` to
distinguish a retraction from a correction or expression of concern.
"""
from __future__ import annotations

import httpx

from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.integrations.publication_integrity.base import ProviderOutcome, VerificationQuery

ENDPOINT = "https://api.crossref.org/works/{doi}"
_TYPE_MAP = {
    "retraction": S.RETRACTED,
    "partial-retraction": S.PARTIALLY_RETRACTED,
    "withdrawal": S.WITHDRAWN,
    "expression-of-concern": S.EXPRESSION_OF_CONCERN,
    "correction": S.CORRECTED,
}


def _notice_types(work: dict) -> list[dict]:
    notices: list[dict] = []
    for key in ("updated-by", "update-to"):
        value = work.get(key)
        if isinstance(value, list):
            notices.extend(item for item in value if isinstance(item, dict))
    return notices


def classify_crossref_work(work: dict, *, provider: str = "crossref") -> ProviderOutcome:
    """Pure classification of a Crossref work record (no network)."""
    notices = _notice_types(work)
    seen: list[str] = []
    chosen: S | None = None
    notice_url: str | None = None
    for notice in notices:
        ntype = str(notice.get("type", "")).strip().lower()
        seen.append(ntype)
        mapped = _TYPE_MAP.get(ntype)
        if mapped is None:
            continue
        # Retraction-family signals win over lesser updates.
        if chosen is None or mapped in (S.RETRACTED, S.PARTIALLY_RETRACTED, S.WITHDRAWN):
            chosen = mapped
        if notice.get("DOI"):
            notice_url = f"https://doi.org/{notice['DOI']}"
    if chosen is None:
        return ProviderOutcome(
            provider=provider, available=True, status=S.NOT_RETRACTED,
            supporting_evidence={"notice_types": seen},
        )
    return ProviderOutcome(
        provider=provider, available=True, status=chosen,
        supporting_evidence={"notice_types": seen},
        retraction_notice_url=notice_url,
    )


class CrossrefProvider:
    name = "crossref"

    def __init__(self, *, timeout_seconds: float = 20.0) -> None:
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)

    def verify(self, query: VerificationQuery) -> ProviderOutcome:
        if not query.doi:
            return ProviderOutcome(provider=self.name, available=False, status=S.STATUS_UNKNOWN,
                                   notes="no_doi")
        try:
            response = httpx.get(ENDPOINT.format(doi=query.doi), timeout=self._timeout,
                                 headers={"Accept": "application/json"})
            response.raise_for_status()
            work = response.json().get("message", {})
        except Exception as exc:  # noqa: BLE001 - unavailable provider is not verification
            return ProviderOutcome(provider=self.name, available=False, status=S.STATUS_UNKNOWN,
                                   notes=f"provider_unavailable: {type(exc).__name__}")
        return classify_crossref_work(work, provider=self.name)