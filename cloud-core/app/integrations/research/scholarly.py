"""
Scholarly metadata providers for federated research: Crossref, PubMed (NCBI E-utilities),
Europe PMC. Real HTTP clients against fixed official hosts only (no user-supplied URL is ever
requested — SSRF-safe by construction); the transport is injectable for tests.

A provider reports only what it RETURNED: metadata, and an abstract when the API included one.
It never downloads or claims full text. Open-access full-text *locations* are recorded as
acquisition paths, not as accessed content.
"""
from __future__ import annotations

import html
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from threading import Lock
from urllib.parse import quote

import httpx

from app.core.config import settings

CROSSREF = "https://api.crossref.org"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EUROPEPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
OPENALEX = "https://api.openalex.org"
SEMANTIC_SCHOLAR = "https://api.semanticscholar.org/graph/v1"
ARXIV = "https://export.arxiv.org/api"
OPENAIRE = "https://api.openaire.eu/graph/v3"
CORE = "https://api.core.ac.uk/v3"
DOAJ = "https://doaj.org/api/v4"
CLINICAL_TRIALS = "https://clinicaltrials.gov/api/v2"
ERIC = "https://api.ies.ed.gov/eric/"
DATACITE = "https://api.datacite.org"
ZENODO = "https://zenodo.org/api"
SCOPUS = "https://api.elsevier.com/content/search/scopus"
WOS_STARTER = "https://api.clarivate.com/apis/wos-starter/v1"
IEEE_XPLORE = "https://ieeexploreapi.ieee.org/api/v1/search/articles"
SCIENCEDIRECT = "https://api.elsevier.com/content/search/sciencedirect"
SPRINGER_NATURE = "https://api.springernature.com/meta/v2/json"
WILEY_SRU = "https://onlinelibrary.wiley.com/action/sru"
WILEY_NEXUS_SEARCH = "https://nexus.wiley.com/api/search_publications"
ALLOWED_HOSTS = {"api.crossref.org", "eutils.ncbi.nlm.nih.gov", "www.ebi.ac.uk", "api.openalex.org", "api.semanticscholar.org", "export.arxiv.org", "api.openaire.eu", "api.core.ac.uk", "doaj.org", "clinicaltrials.gov", "api.ies.ed.gov", "api.datacite.org", "zenodo.org", "api.elsevier.com", "api.clarivate.com", "ieeexploreapi.ieee.org", "api.springernature.com", "onlinelibrary.wiley.com", "nexus.wiley.com"}
_ARXIV_LOCK = Lock()
_ARXIV_LAST_REQUEST = 0.0
TIMEOUT = httpx.Timeout(15.0, connect=5.0)


@dataclass
class ScholarlyRecord:
    provider: str
    external_id: str | None
    title: str | None
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    abstract: str | None = None
    publisher: str | None = None
    journal: str | None = None
    year: str | None = None
    landing_url: str | None = None
    oa_urls: list[str] = field(default_factory=list)
    open_access: bool | None = None           # None = provider did not say
    license: str | None = None


class ProviderUnavailable(RuntimeError):
    pass


def clean(text: str | None) -> str | None:
    if isinstance(text, dict):
        text = text.get("value") or text.get("text") or text.get("content")
    elif isinstance(text, list):
        text = " ".join(str(item) for item in text if item)
    if not text or not isinstance(text, str):
        return None
    t = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", t).strip() or None


def norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip().lower()
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", d)
    return d or None


def plain_text_query(q: str) -> str:
    """Crossref's query.bibliographic has no boolean syntax: drop operators and quotes."""
    return re.sub(r"\s+", " ", re.sub(r'\b(AND|OR|NOT)\b|[()"]', " ", q)).strip()


class _Base:
    name = "base"

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self) -> httpx.Client:
        ua = f"AI-Operating-Layer/1.0 (mailto:{settings.RESEARCH_CONTACT_EMAIL})" if settings.RESEARCH_CONTACT_EMAIL else "AI-Operating-Layer/1.0"
        return httpx.Client(timeout=TIMEOUT, transport=self._transport, headers={"User-Agent": ua}, follow_redirects=False)

    def _get_text(self, client: httpx.Client, url: str, params: dict) -> str:
        host = httpx.URL(url).host
        if host not in ALLOWED_HOSTS:
            raise ProviderUnavailable(f"host not allowed: {host}")
        try:
            response = client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"{type(exc).__name__}") from None
        if response.status_code != 200:
            raise ProviderUnavailable(f"HTTP {response.status_code}")
        return response.text

    def _get(self, client: httpx.Client, url: str, params: dict) -> dict:
        host = httpx.URL(url).host
        if host not in ALLOWED_HOSTS:           # defence in depth: fixed hosts only
            raise ProviderUnavailable(f"host not allowed: {host}")
        try:
            r = client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"{type(exc).__name__}") from None
        if r.status_code != 200:
            raise ProviderUnavailable(f"HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise ProviderUnavailable("invalid JSON") from None

    def _request_json(self, client: httpx.Client, method: str, url: str, payload: dict) -> dict:
        host = httpx.URL(url).host
        if host not in ALLOWED_HOSTS:
            raise ProviderUnavailable(f"host not allowed: {host}")
        try:
            response = client.request(method, url, json=payload)
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f"{type(exc).__name__}") from None
        if response.status_code != 200:
            raise ProviderUnavailable(f"HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise ProviderUnavailable("invalid JSON") from None


class CrossrefProvider(_Base):
    name = "crossref"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        with self._client() as c:
            data = self._get(c, f"{CROSSREF}/works", {"query.bibliographic": plain_text_query(query), "rows": limit})
        out = []
        for it in (data.get("message") or {}).get("items") or []:
            links = [l.get("URL") for l in it.get("link") or [] if l.get("URL")]
            lic = (it.get("license") or [{}])[0].get("URL") if it.get("license") else None
            year = None
            parts = ((it.get("issued") or {}).get("date-parts") or [[None]])[0]
            if parts and parts[0]:
                year = str(parts[0])
            out.append(ScholarlyRecord(
                provider=self.name, external_id=it.get("DOI"), title=clean((it.get("title") or [None])[0]),
                doi=norm_doi(it.get("DOI")), abstract=clean(it.get("abstract")), publisher=it.get("publisher"),
                journal=(it.get("container-title") or [None])[0], year=year, landing_url=it.get("URL"),
                oa_urls=[], open_access=None, license=lic))
            # Crossref full-text links are publisher links, often paywalled: kept as acquisition paths only.
            out[-1].oa_urls = []
            out[-1].landing_url = out[-1].landing_url or (links[0] if links else None)
        return out


class PubMedProvider(_Base):
    name = "pubmed"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        base = {"db": "pubmed", "retmode": "json"}
        if settings.NCBI_API_KEY:
            base["api_key"] = settings.NCBI_API_KEY.get_secret_value()
        with self._client() as c:
            ids = ((self._get(c, f"{EUTILS}/esearch.fcgi", {**base, "term": query, "retmax": limit})
                    .get("esearchresult") or {}).get("idlist") or [])
            if not ids:
                return []
            summ = self._get(c, f"{EUTILS}/esummary.fcgi", {**base, "id": ",".join(ids)}).get("result") or {}
        out = []
        for uid in summ.get("uids") or ids:
            it = summ.get(uid) or {}
            aids = {a.get("idtype"): a.get("value") for a in it.get("articleids") or []}
            out.append(ScholarlyRecord(
                provider=self.name, external_id=str(uid), title=clean(it.get("title")), doi=norm_doi(aids.get("doi")),
                pmid=str(uid), pmcid=aids.get("pmc"), abstract=None,  # esummary carries no abstract
                publisher=None, journal=it.get("fulljournalname") or it.get("source"),
                year=(it.get("pubdate") or "")[:4] or None))
        return out


class EuropePMCProvider(_Base):
    name = "europepmc"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        with self._client() as c:
            data = self._get(c, f"{EUROPEPMC}/search", {"query": query, "format": "json", "resultType": "core", "pageSize": limit})
        out = []
        for it in (data.get("resultList") or {}).get("result") or []:
            urls = [u for u in ((it.get("fullTextUrlList") or {}).get("fullTextUrl") or [])]
            oa = [u.get("url") for u in urls if (u.get("availability") or "").lower().startswith("open access") and u.get("url")]
            oa_flag = {"Y": True, "N": False}.get(it.get("isOpenAccess"))
            out.append(ScholarlyRecord(
                provider=self.name, external_id=it.get("id"), title=clean(it.get("title")), doi=norm_doi(it.get("doi")),
                pmid=it.get("pmid"), pmcid=it.get("pmcid"), abstract=clean(it.get("abstractText")),
                publisher=None, journal=((it.get("journalInfo") or {}).get("journal") or {}).get("title") or it.get("journalTitle"),
                year=str(it.get("pubYear")) if it.get("pubYear") else None, oa_urls=oa, open_access=oa_flag,
                license=it.get("license")))
        return out



class OpenAlexProvider(_Base):
    """OpenAlex works metadata and landing links."""

    name = "openalex"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        params = {"search": query, "per-page": max(1, min(int(limit), 200)),
                  "select": "id,doi,title,publication_year,primary_location,open_access"}
        if settings.RESEARCH_CONTACT_EMAIL:
            params["mailto"] = settings.RESEARCH_CONTACT_EMAIL
        with self._client() as client:
            data = self._get(client, f"{OPENALEX}/works", params)
        output = []
        for item in data.get("results") or []:
            doi = norm_doi(item.get("doi"))
            location = item.get("primary_location") or {}
            source = location.get("source") or {}
            oa = item.get("open_access") or {}
            output.append(ScholarlyRecord(
                provider=self.name, external_id=item.get("id"), title=clean(item.get("title")),
                doi=doi, journal=source.get("display_name"),
                year=str(item.get("publication_year")) if item.get("publication_year") else None,
                landing_url=location.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else item.get("id")),
                oa_urls=[oa["oa_url"]] if oa.get("oa_url") else [],
                open_access=oa.get("is_oa"),
            ))
        return output



class SemanticScholarProvider(_Base):
    """Semantic Scholar Academic Graph paper search."""

    name = "semantic_scholar"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        fields = "paperId,title,year,externalIds,url,abstract,journal"
        with self._client() as client:
            data = self._get(client, f"{SEMANTIC_SCHOLAR}/paper/search", {
                "query": query, "limit": max(1, min(int(limit), 100)), "fields": fields,
            })
        records = []
        for item in data.get("data") or []:
            ext = item.get("externalIds") or {}
            journal = item.get("journal") or {}
            records.append(ScholarlyRecord(
                provider=self.name, external_id=item.get("paperId"),
                title=clean(item.get("title")), doi=norm_doi(ext.get("DOI")),
                abstract=clean(item.get("abstract")), journal=clean(journal.get("name")),
                year=str(item.get("year")) if item.get("year") else None,
                landing_url=item.get("url"),
            ))
        return records


class ArxivProvider(_Base):
    """arXiv Atom API; requests are serialized with the API's three-second courtesy interval."""

    name = "arxiv"
    ATOM = "{http://www.w3.org/2005/Atom}"
    ARXIV_NS = "{http://arxiv.org/schemas/atom}"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        global _ARXIV_LAST_REQUEST
        with _ARXIV_LOCK:
            wait = 3.0 - (time.monotonic() - _ARXIV_LAST_REQUEST)
            if wait > 0:
                time.sleep(wait)
            with self._client() as client:
                xml_text = self._get_text(client, f"{ARXIV}/query", {
                    "search_query": f"all:{query}", "start": 0,
                    "max_results": max(1, min(int(limit), 100)),
                })
            _ARXIV_LAST_REQUEST = time.monotonic()
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            raise ProviderUnavailable("invalid Atom response") from None
        records = []
        for entry in root.findall(f"{self.ATOM}entry"):
            title = entry.findtext(f"{self.ATOM}title")
            abstract = entry.findtext(f"{self.ATOM}summary")
            landing = entry.findtext(f"{self.ATOM}id")
            published = entry.findtext(f"{self.ATOM}published") or ""
            doi = entry.findtext(f"{self.ARXIV_NS}doi")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=landing, title=clean(title),
                doi=norm_doi(doi), abstract=clean(abstract),
                year=published[:4] or None, landing_url=landing,
            ))
        return records


class OpenAIREProvider(_Base):
    """OpenAIRE Graph v3 research-product search."""

    name = "openaire"

    @staticmethod
    def _title(value):
        if isinstance(value, dict):
            return value.get("value") or value.get("title")
        if isinstance(value, list):
            return OpenAIREProvider._title(value[0]) if value else None
        return value

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        with self._client() as client:
            data = self._get(client, f"{OPENAIRE}/research-products", {
                "search": query, "type": "publication",
                "page": 1, "pageSize": max(1, min(int(limit), 100)),
            })
        records = []
        for item in data.get("results") or []:
            pids = item.get("pids") or item.get("pid") or []
            if isinstance(pids, dict):
                pids = [pids]
            doi = None
            for pid in pids:
                if isinstance(pid, dict) and str(pid.get("scheme") or pid.get("type") or "").lower() == "doi":
                    doi = pid.get("value") or pid.get("id")
                    break
            raw_id = item.get("id")
            landing = item.get("url") or item.get("landingPage")
            if not landing and raw_id:
                landing = f"{OPENAIRE}/research-products/{quote(str(raw_id), safe='')}"
            year = item.get("publicationYear") or item.get("year")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(raw_id) if raw_id else None,
                title=clean(self._title(item.get("mainTitle") or item.get("title"))),
                doi=norm_doi(doi), abstract=clean(item.get("description") or item.get("abstract")),
                publisher=clean(item.get("publisher")), year=str(year) if year else None,
                landing_url=landing,
            ))
        return records


class CoreProvider(_Base):
    """CORE API v3 works search; an organization API key is required."""

    name = "core"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("CORE API key is not configured")
        with self._client() as client:
            client.headers["Authorization"] = f"Bearer {self.api_key}"
            data = self._get(client, f"{CORE}/search/works/", {
                "q": query, "limit": max(1, min(int(limit), 100)),
            })
        records = []
        for item in data.get("results") or []:
            raw_id = item.get("id")
            landing = item.get("url") or (f"https://core.ac.uk/works/{raw_id}" if raw_id else None)
            fulltext = item.get("downloadUrl")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(raw_id) if raw_id else None,
                title=clean(item.get("title")), doi=norm_doi(item.get("doi")),
                abstract=clean(item.get("abstract")), publisher=clean(item.get("publisher")),
                year=str(item.get("yearPublished")) if item.get("yearPublished") else None,
                landing_url=landing, oa_urls=[fulltext] if fulltext else [],
                open_access=True if fulltext else None,
            ))
        return records


class DoajProvider(_Base):
    """DOAJ v4 article metadata search."""

    name = "doaj"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        endpoint = f"{DOAJ}/search/articles/{quote(query, safe='')}"
        with self._client() as client:
            data = self._get(client, endpoint, {
                "page": 1, "pageSize": max(1, min(int(limit), 100)),
            })
        records = []
        for item in data.get("results") or []:
            bib = item.get("bibjson") or {}
            doi = next((identifier.get("id") for identifier in bib.get("identifier") or []
                        if str(identifier.get("type") or "").lower() == "doi"), None)
            links = [link.get("url") for link in bib.get("link") or [] if link.get("url")]
            raw_id = item.get("id")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(raw_id) if raw_id else None,
                title=clean(bib.get("title")), doi=norm_doi(doi),
                abstract=clean(bib.get("abstract")),
                journal=clean((bib.get("journal") or {}).get("title")),
                year=str(bib.get("year")) if bib.get("year") else None,
                landing_url=f"https://doaj.org/article/{quote(str(raw_id), safe='')}" if raw_id else (links[0] if links else None),
                oa_urls=links, open_access=True,
            ))
        return records


class ClinicalTrialsProvider(_Base):
    """ClinicalTrials.gov API v2 registry search; returns study metadata, not publications."""

    name = "clinicaltrials"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        with self._client() as client:
            data = self._get(client, f"{CLINICAL_TRIALS}/studies", {
                "query.term": plain_text_query(query),
                "pageSize": max(1, min(int(limit), 100)),
                "format": "json",
            })
        records = []
        for study in data.get("studies") or []:
            protocol = study.get("protocolSection") or {}
            identification = protocol.get("identificationModule") or {}
            description = protocol.get("descriptionModule") or {}
            status = protocol.get("statusModule") or {}
            sponsor = protocol.get("sponsorCollaboratorsModule") or {}
            lead = sponsor.get("leadSponsor") or {}
            nct_id = identification.get("nctId")
            if not nct_id:
                continue
            first_posted = (status.get("studyFirstPostDateStruct") or {}).get("date")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(nct_id),
                title=clean(identification.get("briefTitle") or identification.get("officialTitle")),
                abstract=clean(description.get("briefSummary")),
                publisher=clean(lead.get("name")), journal="ClinicalTrials.gov",
                year=str(first_posted)[:4] if first_posted else None,
                landing_url=f"https://clinicaltrials.gov/study/{quote(str(nct_id), safe='')}",
            ))
        return records


class EricProvider(_Base):
    """ERIC education research metadata API."""

    name = "eric"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        value = plain_text_query(query).replace("\\", "\\\\").replace('"', '\\"')
        eric_query = f'title:"{value}" OR description:"{value}"'
        with self._client() as client:
            data = self._get(client, ERIC, {
                "search": eric_query, "format": "json", "start": 0,
                "rows": max(20, min(int(limit), 200)),
                "fields": "id,title,author,description,source,publicationdate,peerreviewed,fulltext",
            })
        response = data.get("response") or {}
        items = response.get("docs") or data.get("results") or data.get("records") or []
        records = []
        for item in items[:max(1, min(int(limit), 200))]:
            raw_id = item.get("id")
            if not raw_id:
                continue
            pubdate = item.get("publicationdate") or item.get("pubdate") or item.get("publicationDate")
            fulltext = item.get("fulltext")
            has_fulltext = fulltext is True or str(fulltext).strip().lower() in {"1", "true", "yes"}
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(raw_id),
                title=clean(item.get("title")), abstract=clean(item.get("description")),
                publisher=clean(item.get("publisher")), journal=clean(item.get("source")),
                year=str(pubdate)[:4] if pubdate else None,
                landing_url=f"https://eric.ed.gov/?id={quote(str(raw_id), safe='')}",
                open_access=True if has_fulltext else None,
            ))
        return records


class DataCiteProvider(_Base):
    """DataCite public API search for registered research-output DOI metadata."""

    name = "datacite"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        with self._client() as client:
            data = self._get(client, f"{DATACITE}/dois", {
                "query": plain_text_query(query), "page[size]": max(1, min(int(limit), 100)),
            })
        records = []
        for item in data.get("data") or []:
            attributes = item.get("attributes") or {}
            titles = attributes.get("titles") or []
            title = next((part.get("title") for part in titles if isinstance(part, dict) and part.get("title")), None)
            descriptions = attributes.get("descriptions") or []
            abstract = next((part.get("description") for part in descriptions
                             if isinstance(part, dict) and str(part.get("descriptionType") or "").lower() == "abstract"), None)
            rights = attributes.get("rightsList") or []
            right = rights[0] if rights and isinstance(rights[0], dict) else {}
            doi = norm_doi(item.get("id") or attributes.get("doi"))
            landing = attributes.get("url") or (f"https://doi.org/{doi}" if doi else None)
            publisher = attributes.get("publisher")
            if isinstance(publisher, dict):
                publisher = publisher.get("name")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=doi or str(item.get("id") or ""),
                title=clean(title), doi=doi, abstract=clean(abstract),
                publisher=clean(publisher),
                year=str(attributes.get("publicationYear")) if attributes.get("publicationYear") else None,
                landing_url=landing,
                license=clean(right.get("rightsUri") or right.get("rightsIdentifier") or right.get("rights")),
            ))
        return records


class ZenodoProvider(_Base):
    """Zenodo public search for published research outputs and repository records."""

    name = "zenodo"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        with self._client() as client:
            data = self._get(client, f"{ZENODO}/records", {
                "q": plain_text_query(query), "size": max(1, min(int(limit), 25)),
                "page": 1, "sort": "bestmatch",
            })
        hits = (data.get("hits") or {}).get("hits") or []
        records = []
        for item in hits:
            metadata = item.get("metadata") or {}
            raw_id = item.get("id")
            doi = norm_doi(metadata.get("doi"))
            landing = (item.get("links") or {}).get("html") or (
                f"https://zenodo.org/records/{quote(str(raw_id), safe='')}" if raw_id else None
            )
            access = str(metadata.get("access_right") or "").lower()
            license_info = metadata.get("license") or {}
            license_value = license_info.get("id") if isinstance(license_info, dict) else license_info
            publication_date = metadata.get("publication_date")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(raw_id) if raw_id else doi,
                title=clean(metadata.get("title")), doi=doi,
                abstract=clean(metadata.get("description")),
                publisher=clean(metadata.get("publisher")),
                journal=clean(metadata.get("journal_title")),
                year=str(publication_date)[:4] if publication_date else None,
                landing_url=landing,
                open_access=True if access == "open" else (False if access in {"restricted", "closed", "embargoed"} else None),
                license=clean(license_value),
            ))
        return records


class ScopusProvider(_Base):
    """Elsevier Scopus Search API; data access depends on API and institution entitlements."""

    name = "scopus"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("Scopus API key is not configured")
        clean_query = plain_text_query(query)
        with self._client() as client:
            client.headers.update({"X-ELS-APIKey": self.api_key, "Accept": "application/json"})
            data = self._get(client, SCOPUS, {
                "query": f"TITLE-ABS-KEY({clean_query})",
                "start": 0, "count": max(1, min(int(limit), 25)), "view": "STANDARD",
            })
        search_results = data.get("search-results") or {}
        entries = search_results.get("entry") or []
        if isinstance(entries, dict):
            entries = [entries]
        records = []
        for item in entries:
            eid = item.get("eid")
            doi = norm_doi(item.get("prism:doi"))
            landing = (
                f"https://www.scopus.com/record/display.uri?eid={quote(str(eid), safe='')}"
                if eid else item.get("prism:url")
            )
            cover_date = item.get("prism:coverDate")
            access = str(item.get("openaccess") or "").strip().lower()
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(eid) if eid else doi,
                title=clean(item.get("dc:title")), doi=doi,
                abstract=clean(item.get("dc:description") or item.get("description")),
                publisher=clean(item.get("dc:publisher")),
                journal=clean(item.get("prism:publicationName")),
                year=str(cover_date)[:4] if cover_date else None,
                landing_url=landing,
                open_access=True if access in {"1", "true", "yes"} else None,
            ))
        return records


class WebOfScienceStarterProvider(_Base):
    """Clarivate Web of Science Starter API; plan and daily quotas apply."""

    name = "wos_starter"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("Web of Science Starter API key is not configured")
        with self._client() as client:
            client.headers.update({"X-ApiKey": self.api_key, "Accept": "application/json"})
            data = self._get(client, f"{WOS_STARTER}/documents", {
                "q": f"TS=({plain_text_query(query)})",
                "db": "WOS", "limit": max(1, min(int(limit), 25)), "page": 1,
            })
        hits = data.get("hits") or []
        if isinstance(hits, dict):
            hits = [hits]
        records = []
        for item in hits:
            identifiers = item.get("identifiers") or {}
            source = item.get("source") or {}
            links = item.get("links") or {}
            uid = item.get("uid")
            doi = norm_doi(identifiers.get("doi"))
            landing = links.get("record")
            if not landing and uid:
                landing = f"https://www.webofscience.com/wos/woscc/full-record/{quote(str(uid), safe='')}"
            year = source.get("publish_year")
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(uid) if uid else (doi or None),
                title=clean(item.get("title")), doi=doi, pmid=identifiers.get("pmid"),
                journal=clean(source.get("source_title")),
                year=str(year) if year else None, landing_url=landing,
            ))
        return records


class IeeeXploreProvider(_Base):
    """IEEE Xplore Metadata API; returns bibliographic metadata, never fetches full text."""

    name = "ieee_xplore"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("IEEE Xplore API key is not configured")
        with self._client() as client:
            data = self._get(client, IEEE_XPLORE, {
                "apikey": self.api_key, "format": "json",
                "querytext": plain_text_query(query),
                "max_records": max(1, min(int(limit), 25)), "start_record": 1,
            })
        articles = data.get("articles") or []
        if isinstance(articles, dict):
            articles = [articles]
        records = []
        for item in articles:
            article_number = item.get("article_number")
            doi = norm_doi(item.get("doi"))
            access = str(item.get("accessType") or "").strip().lower()
            landing = item.get("abstract_url") or item.get("html_url")
            if not landing and article_number:
                landing = f"https://ieeexplore.ieee.org/document/{quote(str(article_number), safe='')}"
            oa_urls = []
            if access == "open access":
                oa_urls = [url for url in (item.get("html_url"), item.get("pdf_url")) if url]
            records.append(ScholarlyRecord(
                provider=self.name, external_id=str(article_number) if article_number else doi,
                title=clean(item.get("title")), doi=doi,
                abstract=clean(item.get("abstract")), publisher=clean(item.get("publisher")),
                journal=clean(item.get("publication_title")),
                year=str(item.get("publication_year"))[:4] if item.get("publication_year") else None,
                landing_url=landing, oa_urls=oa_urls,
                open_access=True if access == "open access" else (
                    False if access == "locked" else None
                ),
                license=clean(item.get("accessType")),
            ))
        return records

class ScienceDirectProvider(_Base):
    """Elsevier ScienceDirect Search API v2; verified entitlement and quota apply."""

    name = "sciencedirect"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("ScienceDirect API key is not configured")
        with self._client() as client:
            client.headers.update({
                "X-ELS-APIKey": self.api_key,
                "Accept": "application/json",
                "Content-Type": "application/json",
            })
            data = self._request_json(client, "PUT", SCIENCEDIRECT, {
                "qs": plain_text_query(query)[:250],
                "display": {"offset": 0, "show": 25, "sortBy": "relevance"},
            })
        records = []
        for item in data.get("results") or []:
            doi = norm_doi(item.get("doi"))
            publication_date = item.get("publicationDate")
            access = item.get("openAccess")
            records.append(ScholarlyRecord(
                provider=self.name,
                external_id=str(item.get("pii") or doi or item.get("uri") or ""),
                title=clean(item.get("title")),
                doi=doi,
                journal=clean(item.get("sourceTitle")),
                year=str(publication_date)[:4] if publication_date else None,
                landing_url=item.get("uri"),
                open_access=access if isinstance(access, bool) else None,
            ))
        return records


class SpringerNatureProvider(_Base):
    """Springer Nature Meta API; API key and applicable terms apply."""

    name = "springer_nature"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("Springer Nature API key is not configured")
        with self._client() as client:
            data = self._get(client, SPRINGER_NATURE, {
                "api_key": self.api_key,
                "q": f"keyword:{plain_text_query(query)}",
                "s": 1,
                "p": max(1, min(int(limit), 25)),
            })
        records = []
        for item in data.get("records") or []:
            doi = norm_doi(item.get("doi"))
            publication_date = item.get("publicationDate") or item.get("publicationYear")
            raw_url = item.get("url")
            if isinstance(raw_url, list):
                first_url = raw_url[0] if raw_url else None
                raw_url = (first_url.get("value") or first_url.get("url")) if isinstance(first_url, dict) else first_url
            open_access = item.get("openaccess")
            records.append(ScholarlyRecord(
                provider=self.name,
                external_id=doi or str(item.get("identifier") or raw_url or ""),
                title=clean(item.get("title")),
                doi=doi,
                abstract=clean(item.get("abstract")),
                journal=clean(item.get("publicationName") or item.get("journalTitle")),
                publisher=clean(item.get("publisher")),
                year=str(publication_date)[:4] if publication_date else None,
                landing_url=raw_url,
                open_access=True if open_access is True or str(open_access or "").lower() == "true" else None,
            ))
        return records


class WileyFederatedSearchProvider(_Base):
    """Wiley Online Library SRU discovery API; returns at most 20 metadata records."""

    name = "wiley_sru"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        text_query = plain_text_query(query).replace("\\", "\\\\").replace('"', '\\"')
        with self._client() as client:
            client.headers.update({"Accept": "application/xml"})
            body = self._get_text(client, WILEY_SRU, {
                "operation": "searchRetrieve",
                "version": "2.0",
                "query": f'cql.anywhere="{text_query}"',
                "maximumRecords": max(1, min(int(limit), 20)),
                "startRecord": 1,
                "facetLimit": 0,
            })
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise ProviderUnavailable("invalid XML") from None
        records = []
        for record_data in root.iter():
            if record_data.tag.rsplit("}", 1)[-1].lower() != "recorddata":
                continue
            values: dict[str, list[str]] = {}
            for field in record_data.iter():
                name = field.tag.rsplit("}", 1)[-1].lower()
                value = clean(field.text)
                if value:
                    values.setdefault(name, []).append(value)
            identifier = next(iter(values.get("identifier") or []), None)
            doi = norm_doi(identifier) if identifier and (
                identifier.lower().startswith(("10.", "doi:", "https://doi.org/", "http://doi.org/"))
            ) else None
            landing = next(iter(values.get("url") or []), None)
            if not landing and doi:
                landing = f"https://doi.org/{doi}"
            publication_date = next(iter(values.get("date") or []), None)
            records.append(ScholarlyRecord(
                provider=self.name,
                external_id=doi or landing or str(len(records) + 1),
                title=next(iter(values.get("title") or []), None),
                doi=doi,
                abstract=next(iter(values.get("description") or []), None),
                journal=next(iter(values.get("ispartof") or []), None),
                year=str(publication_date)[:4] if publication_date else None,
                landing_url=landing,
            ))
        return records


class WileyNexusProvider(_Base):
    """Wiley Nexus publication search; key entitlements and rate limits apply."""

    name = "wiley_nexus"

    def __init__(self, api_key: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(transport)
        self.api_key = api_key

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        if not self.api_key:
            raise ProviderUnavailable("Wiley Nexus API key is not configured")
        with self._client() as client:
            client.headers.update({"X-Api-Key": self.api_key, "Accept": "application/json"})
            data = self._request_json(client, "POST", WILEY_NEXUS_SEARCH, {
                "query": str(query or "")[:2000],
                "max_results": max(1, min(int(limit), 25)),
            })
        records = []
        for item in data.get("results") or []:
            metadata = item.get("metadata") or {}
            identifier = metadata.get("identifier")
            passage = clean(item.get("text"))
            doi = norm_doi(identifier) if identifier and (
                str(identifier).lower().startswith(("10.", "doi:", "https://doi.org/", "http://doi.org/"))
            ) else None
            landing = item.get("wol_link") or (f"https://doi.org/{doi}" if doi else None)
            publication_date = metadata.get("publication_date") or metadata.get("publication_year")
            records.append(ScholarlyRecord(
                provider=self.name,
                external_id=doi or str(identifier or landing or ""),
                title=clean(metadata.get("title")),
                doi=doi,
                abstract=passage[:1000] if passage else None,
                journal=clean(metadata.get("publication_name")),
                year=str(publication_date)[:4] if publication_date else None,
                landing_url=landing,
            ))
        return records


def knowledge_search_providers(transport: httpx.BaseTransport | None = None, api_keys: dict | None = None) -> list:
    api_keys = api_keys or {}
    return [
        CrossrefProvider(transport), PubMedProvider(transport), EuropePMCProvider(transport), OpenAlexProvider(transport),
        SemanticScholarProvider(transport), ArxivProvider(transport), OpenAIREProvider(transport),
        DoajProvider(transport), CoreProvider(api_keys.get("core"), transport),
        ClinicalTrialsProvider(transport), EricProvider(transport),
        DataCiteProvider(transport), ZenodoProvider(transport),
        ScopusProvider(api_keys.get("scopus"), transport),
        WebOfScienceStarterProvider(api_keys.get("wos_starter"), transport),
        IeeeXploreProvider(api_keys.get("ieee_xplore"), transport),
        ScienceDirectProvider(api_keys.get("sciencedirect"), transport),
        SpringerNatureProvider(api_keys.get("springer_nature"), transport),
        WileyFederatedSearchProvider(transport), WileyNexusProvider(api_keys.get("wiley_nexus"), transport),
    ]


class NotConfiguredWebProvider:
    """Placeholder for 'Web / other providers': no web search API is configured on this AI Core."""
    name = "web"

    def search(self, query: str, limit: int = 20) -> list[ScholarlyRecord]:
        raise NotImplementedError("no web search provider configured")


def default_providers(transport: httpx.BaseTransport | None = None) -> list:
    return [CrossrefProvider(transport), PubMedProvider(transport), EuropePMCProvider(transport), NotConfiguredWebProvider()]
