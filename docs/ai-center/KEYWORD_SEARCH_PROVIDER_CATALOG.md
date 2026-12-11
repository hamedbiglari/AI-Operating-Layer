# Federated Search Provider Catalog

This catalog documents the provider groups available to AIOL keyword discovery. The user chooses sources per run; the selected provider IDs and each provider's result and error counts are saved with the search history.

## Scientific and scholarly sources

There are 20 selectable scholarly metadata sources in this catalog. API-key or subscription-backed sources are opt-in and unchecked by default; Wiley's public SRU source is available without a key.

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
| [Scopus](https://dev.elsevier.com/sc_search_tips.html) | Curated multidisciplinary abstracts and citation metadata | Elsevier API key plus product entitlement; opt-in, up to 25 records per phrase |
| [Web of Science Starter](https://developer.clarivate.com/apis/wos-starter) | Bibliographic records and metadata checks from Web of Science | Registered API key; plan-specific daily limits; opt-in, up to 25 records per phrase |
| [IEEE Xplore](https://developer.ieee.org/) | IEEE publication bibliographic metadata and abstracts where available | IEEE API key; terms and quotas apply; opt-in, up to 25 records per phrase; metadata only |
| [ScienceDirect](https://dev.elsevier.com/tecdoc_sdsearch_migration.html) | Elsevier journal and book-chapter search metadata | Native Search API v2; separate verified entitlement; opt-in, 25 records per phrase |
| [Springer Nature Metadata API](https://dev.springernature.com/docs/api-endpoints/meta-api/) | Metadata for Springer Nature journal articles, chapters, and protocols | Meta API v2; API key and API terms; opt-in, up to 25 records per phrase |
| [Wiley Online Library SRU](https://onlinelibrary.wiley.com/library-info/resources/discovery) | Wiley article and book search, including DOI, abstract, and source links | Public federated SRU API, no registration; maximum 20 records per phrase |
| [Wiley Nexus](https://nexus.wiley.com/playground/docs/v1/api-reference/search-publications) | Entitled Wiley and partner collections, with passage-ranked search and bibliography | Organization API key and collection entitlements; opt-in, rate limits apply; stores metadata plus a short API passage, ignores full-text download tokens |

ClinicalTrials.gov adds trial registry records; it is not a substitute for trial publications or evidence appraisal. ERIC adds education literature and grey literature. DataCite and Zenodo broaden discovery to research outputs, data, and software, with overlap against OpenAIRE and other registries. Scopus, ScienceDirect, Web of Science Starter, IEEE Xplore, Springer Nature Metadata, and Wiley Nexus are optional, key-gated sources; their checkboxes start off. An administrator must confirm product entitlement, API terms, and quotas before use. ScienceDirect requires a verified Elsevier entitlement; its API key alone does not grant content access. IEEE Xplore's API terms restrict bulk redistribution; this connector presents per-query metadata only and never downloads or republishes full text. Wiley SRU is a separate public discovery interface and is capped at 20 results per phrase. Wiley Nexus rate limits and collection entitlements follow the organization's key; the connector ignores short-lived full-text download tokens and stores only bibliographic metadata plus a short provider passage. ACM Digital Library still has no verified, supported API integration in this application, so it remains a site-limited general web-search target rather than a direct catalog API. Confirm each subscription provider's terms and daily limits before large runs.

## General web search engines

There are 11 general-web sources: Brave, seven SerpApi engine choices, DeepSeek, Exa, and Tavily. Exa and Tavily are key-gated and opt-in.

| Source ID | Search source | Access path |
| --- | --- | --- |
| `brave` | Brave Web | Brave Search API |
| `deepseek` | [DeepSeek Search API](https://api-docs.deepseek.com/api/search/) | Official API; admin key; metadata and snippets only; at most 50 results per phrase; country filter unavailable |
| `exa` | [Exa Search API](https://docs.exa.ai/reference/search) | Official API; admin key; Lite mode; metadata only, no page text requested; at most 100 results per phrase; ISO country localization |
| `tavily` | [Tavily Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) | Official API; admin key; basic mode; one short excerpt per result, raw page text and generated answer disabled; at most 20 results per phrase; language boost, no country filter |
| `google` | [Google Web](https://serpapi.com/search-api) | SerpApi third-party engine |
| `bing` | [Bing Web](https://serpapi.com/bing-search-api) | SerpApi third-party engine |
| `yahoo` | [Yahoo Web](https://serpapi.com/yahoo-search-api) | SerpApi third-party engine |
| `duckduckgo` | [DuckDuckGo Web](https://serpapi.com/duckduckgo-search-api) | SerpApi third-party engine |
| `yandex` | [Yandex Web](https://serpapi.com/yandex-search-api) | SerpApi third-party engine |
| `baidu` | [Baidu Web](https://serpapi.com/baidu-search-api) | SerpApi third-party engine |
| `google_scholar` | [Google Scholar](https://serpapi.com/google-scholar-api) | SerpApi third-party engine |

The SerpApi, DeepSeek, Exa, and Tavily credentials are encrypted and stored per organization. Selected sources produce separate API calls and may incur charges or consume provider credits under the configured plan. The UI estimates base requests by phrase and selected source, plus SerpApi pagination; Exa-reported dollar cost and Tavily-reported credit usage are included in run status when the providers return them. Exa Lite supports at most 100 metadata results per phrase and accepts ISO country localization. Tavily Search supports at most 20 results per phrase, returns a short provider excerpt, and uses the selected language as a ranking boost without applying the country filter. DeepSeek Search supports at most 50 results per phrase and does not accept a country-code filter. These key-gated sources are optional and unchecked by default. Check current provider plans, quotas, terms, and budget before large runs.

## Integrity and coverage rules

- Source cards preserve provider attribution, exact matching phrase, rank, and result snapshot.
- Duplicate URLs merge across sources while retaining each source attribution.
- A missing credential, rate limit, provider error, or result budget cap is visible in the run status.
- Search result metadata is not proof that the page's full text was read. Exa Lite requests no page text or highlights; Tavily requests one short excerpt and disables raw page content and generated answers.
- No coverage percentage claims that all online documents exist in the selected indexes.
- Google/Bing/Yahoo are labeled as third-party SerpApi results because their general developer search APIs are not currently available for new raw-result integrations.
- DeepSeek Search is an official bearer-authenticated Search API. This connector requests `need_content=false`, stores only result metadata and short snippets, and leaves full-page reading to the selected-source ingestion flow. Its documented endpoint is limited to 50 results per request and does not provide a country-code parameter. Check [DeepSeek API documentation](https://api-docs.deepseek.com/guides/search/) for current billing and rate limits before large searches.
- Exa Search uses its official Lite mode with no `contents` request, so results remain metadata-only; it accepts up to 100 results and can use the application country code for localization. Tavily Search uses its official basic endpoint, requests one short excerpt, disables raw content and answers, and accepts up to 20 results. It receives the selected base language for ranking but does not apply the application country filter. Both are administrator-key gated and unchecked by default; current cost and credit usage depend on provider plans.
