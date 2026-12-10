# Federated Search Provider Catalog

This catalog documents the provider groups available to AIOL keyword discovery. The user chooses sources per run; the selected provider IDs and each provider's result and error counts are saved with the search history.

## Scientific and scholarly sources

| Provider | Coverage | Connection |
| --- | --- | --- |
| [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) | Publication and DOI metadata from participating publishers and repositories | Direct API |
| [PubMed](https://www.ncbi.nlm.nih.gov/books/NBK25501/) | Biomedical citation records | Direct NCBI E-utilities |
| [Europe PMC](https://europepmc.org/RestfulWebService) | Biomedical publications, abstracts, and open-access links | Direct API |
| [OpenAlex](https://docs.openalex.org/) | Works and open-access metadata across disciplines | Direct API |
| [Semantic Scholar](https://api.semanticscholar.org/api-docs/) | Papers, abstracts when available, author and citation graph metadata | Academic Graph API |
| [arXiv](https://info.arxiv.org/help/api/index.html) | Preprints in covered fields | Atom API; requests are serialized with a courtesy interval |
| [OpenAIRE Graph v3](https://graph.openaire.eu/docs/apis/graph-api/) | Publications, datasets, software, and other research products | Current Graph API |
| [ClinicalTrials.gov](https://clinicaltrials.gov/data-api/api) | Public clinical study registry records | API v2 |
| [ERIC](https://eric.ed.gov/?faq-searching_api=) | Education research, reports, and related grey literature | Public metadata API |
| [DataCite](https://support.datacite.org/docs/rest-api) | Research output DOI metadata, including datasets and software | Public REST API, no authentication |
| [Zenodo](https://developers.zenodo.org/) | Published research outputs, datasets, and software records | Public records API; anonymous page size is capped |
| [DOAJ](https://doaj.org/api/docs) | Article metadata from open-access journals | Article search API |
| [CORE](https://core.ac.uk/services/api) | Open-access works and repository metadata | Direct API; administrator key required |

ClinicalTrials.gov adds trial registry records; it is not a substitute for trial publications or evidence appraisal. ERIC adds education literature and grey literature. DataCite and Zenodo broaden discovery to research outputs, data, and software, with overlap against OpenAIRE and other registries. Scopus, Web of Science, IEEE Xplore, ACM Digital Library, and publisher platforms remain recommended institutional sources when the customer has an eligible subscription and API entitlement. They are not represented as connected until an authorized API integration is configured. CORE and subscription sources can have rate or usage charges; administrators should confirm each provider's terms.

## General web search engines

| Source ID | Search source | Access path |
| --- | --- | --- |
| `brave` | Brave Web | Brave Search API |
| `google` | [Google Web](https://serpapi.com/search-api) | SerpApi third-party engine |
| `bing` | [Bing Web](https://serpapi.com/bing-search-api) | SerpApi third-party engine |
| `yahoo` | [Yahoo Web](https://serpapi.com/yahoo-search-api) | SerpApi third-party engine |
| `duckduckgo` | [DuckDuckGo Web](https://serpapi.com/duckduckgo-search-api) | SerpApi third-party engine |
| `yandex` | [Yandex Web](https://serpapi.com/yandex-search-api) | SerpApi third-party engine |
| `baidu` | [Baidu Web](https://serpapi.com/baidu-search-api) | SerpApi third-party engine |
| `google_scholar` | [Google Scholar](https://serpapi.com/google-scholar-api) | SerpApi third-party engine |

The SerpApi credential is encrypted and stored per organization. A selected engine produces separate API calls and may incur charges. The UI estimates calls as phrase count times selected SerpApi engines before pagination; provider pagination can increase the total. Do not run large lists until an administrator checks the provider plan and budget.

## Integrity and coverage rules

- Source cards preserve provider attribution, exact matching phrase, rank, and result snapshot.
- Duplicate URLs merge across sources while retaining each source attribution.
- A missing credential, rate limit, provider error, or result budget cap is visible in the run status.
- Search result metadata is not proof that the page's full text was read.
- No coverage percentage claims that all online documents exist in the selected indexes.
- Google/Bing/Yahoo are labeled as third-party SerpApi results because their general developer search APIs are not currently available for new raw-result integrations.
