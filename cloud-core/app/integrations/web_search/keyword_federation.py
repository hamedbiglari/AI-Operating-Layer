"""Run-scoped scholarly keyword search using the existing fixed-endpoint catalog clients."""
from itertools import zip_longest
from urllib.parse import quote, urlsplit

from app.integrations.research.scholarly import (
    CrossrefProvider, EuropePMCProvider, ProviderUnavailable, PubMedProvider,
)
from app.integrations.web_search.brave import BraveSearchPage


class ScholarlyKeywordSearch:
    name = "scholarly_federation"
    version = "crossref-pubmed-europepmc-v1"
    # Each catalog client supports one bounded result window per query.
    per_catalog_limit = 100
    max_offset = 14

    def __init__(self, requested_depth):
        self.depth = requested_depth
        self.catalogs = (CrossrefProvider(), PubMedProvider(), EuropePMCProvider())
        self.items = []
        self.warnings = []

    def take_warnings(self):
        warnings, self.warnings = self.warnings, []
        return warnings

    def search(self, *, query, count, offset, country, search_lang):
        if offset == 0:
            self.items = self._collect(query)
        start = offset * count
        page = [dict(item, position=index) for index, item in
                enumerate(self.items[start:start + count], start=1)]
        return BraveSearchPage(page, start + count < len(self.items))

    def _collect(self, query):
        limit = min(self.depth, self.per_catalog_limit)
        batches = []
        capped = False
        for catalog in self.catalogs:
            try:
                records = catalog.search(query, limit=limit)
            except ProviderUnavailable as exc:
                self.warnings.append(("provider_unavailable", f"{catalog.name}: {exc}"))
                continue
            capped |= len(records) >= self.per_catalog_limit
            batches.append(records[:limit])

        by_url = {}
        for group in zip_longest(*batches):
            for record in group:
                if record is None:
                    continue
                url = record.landing_url
                if record.doi:
                    url = "https://doi.org/" + quote(record.doi, safe="/")
                elif record.pmid and record.pmid.isdigit():
                    url = "https://pubmed.ncbi.nlm.nih.gov/" + record.pmid + "/"
                try:
                    parts = urlsplit(url or "")
                    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
                        continue
                except ValueError:
                    continue
                if url not in by_url:
                    by_url[url] = {"url": url, "title": (record.title or "")[:1000], "snippet": record.abstract or "",
                                   "providers": []}
                providers = by_url[url]["providers"]
                if record.provider not in providers:
                    providers.append(record.provider)
        if capped and len(by_url) < self.depth:
            self.warnings.append(("provider_limit", "Scholarly catalog result window reached."))
        return list(by_url.values())[:self.depth]
