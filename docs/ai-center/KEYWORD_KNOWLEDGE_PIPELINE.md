# Keyword & Knowledge Pipeline (ADR-092, REQ-KW-001/002/003/004)

## Status: REQ-KW-001/002/003 IMPLEMENTED; REQ-KW-004 REGISTERED_OPEN

## DB table: knowledge_keywords
Columns: knowledge_object_id, keyword, kind (primary/secondary/long_tail/question/commercial/
transactional/local/scientific/synonym/alias/spelling/entity/customer_question/ai_query),
intent, source, volume, country, language, notes, priority, import_batch, raw (original row),
last_research_task_id (traceability).
Unique: (knowledge_object_id, keyword, kind) — no duplicates, originals kept.

## Import formats (REQ-KW-002)
CSV, Excel (.xlsx / .xls), plain text (one keyword per line), JSON array, manual single entry.
Limits: 5000 keywords per import, 50 000 per knowledge object.
Each row gets a report entry (ok / skipped_duplicate / error).

## Search New Sources (REQ-KW-003)
`POST /knowledge/{ko_id}/keywords/search-sources` with selected keyword IDs:
1. Creates a Research Task per keyword (task type = web_search or custom)
2. Links the task back to the keyword: `last_research_task_id`
3. Returns { research_tasks: [...], keyword_count: N }
Traceability: keyword → research task ID.

## Pipeline intent (REQ-KW-004 — open)
The complete pipeline from keyword to published content:
```
Keyword → Research Task → Source Discovery → Source Ingestion
→ Evidence → Claim → Knowledge Object update → Published content
```
The first two links (keyword → research task) are implemented and traced.
The remaining links (source → evidence → knowledge → published) follow the existing
pipeline (Phase 3/5) but are not yet explicitly traced back to the originating keyword.

## Keywords ≠ SEO metadata
Keywords feed research (→ source discovery → knowledge), not only search-engine optimisation.
The system uses them to detect information gaps and drive content generation.

## Comprehensive web discovery

A federated run saves its exact selected provider IDs with the search terms, result snapshots, per-provider status, and query/result counters. It searches selected providers for each phrase, merges duplicate URLs across providers, and retains the provider and matching phrase for every result. A 50,000 unique-result budget and provider-specific page caps keep a run bounded. The interface estimates SerpApi requests before submission; Google, Bing, Yahoo, DuckDuckGo, Yandex, Baidu, and Google Scholar are separate SerpApi engines and each request may be billable.

The provider catalog has 31 selectable sources: 11 general-web engines and 20 scholarly / research sources, including optional, key-gated DeepSeek, Exa, and Tavily Search APIs. Scholarly providers include Crossref, PubMed, Europe PMC, OpenAlex, Semantic Scholar, arXiv, OpenAIRE Graph v3, ClinicalTrials.gov, ERIC, DataCite, Zenodo, DOAJ, CORE, Scopus, Web of Science Starter, IEEE Xplore, ScienceDirect, Springer Nature Metadata, Wiley Online Library SRU, and Wiley Nexus. CORE, Scopus, ScienceDirect, Web of Science Starter, IEEE Xplore, Springer Nature, and Wiley Nexus require administrator-managed API keys; ScienceDirect also requires its own verified Elsevier entitlement. The subscription/API-key sources are opt-in and unchecked by default; verify entitlements, terms, and quotas before use. Wiley SRU is a public search API capped at 20 records per phrase. The Wiley Nexus adapter ignores short-lived full-text tokens and stores bibliographic metadata plus a short provider passage. General web search includes Brave's direct API, the SerpApi engines, and the official DeepSeek, Exa, and Tavily Search APIs. DeepSeek is admin-key gated, returns up to 50 metadata/snippet results per phrase, does not apply the selected country filter, and its direct API usage can incur charges; no full-page content is requested. Exa is admin-key gated, uses Lite mode without requesting page text or highlights, returns up to 100 metadata results per phrase, supports ISO country localization, and exposes provider-reported cost when available. Tavily is admin-key gated, uses basic search with one short excerpt and raw page content/answers disabled, returns up to 20 results per phrase, uses language for ranking, and does not apply the selected country filter; provider-reported credits are shown when available. Both new APIs are optional and unchecked by default. Search results are metadata and snippets; a result is not treated as read full text until a user selects it and the guarded ingestion path succeeds.

Google's Custom Search JSON API is closed to new customers and existing customers must transition by January 1, 2027. Microsoft's Bing Search APIs were retired on August 11, 2025. Yahoo Japan's official developer web-search API was discontinued in 2013. Therefore, Google/Bing/Yahoo result collection is explicitly labeled as a third-party SerpApi integration, not as an official search-engine API. The SerpApi administrator key is encrypted at rest and only administrators can configure it.

Selected URLs are read through the guarded ingestion path. Successfully read documents are preselected on the knowledge-update screen; the user reviews the update policy and starts the update. Failed reads remain visible for review and are excluded. A later update reruns the saved phrases and adds newly discovered sources to the next knowledge version.

Search indexes, APIs, and provider result caps are incomplete snapshots. The exact returned count describes providers that actually ran; it cannot prove that every online source was found. The session shows configured, unavailable, rate-limited, and not-configured providers so a partial search cannot appear complete.

Provider list and connection requirements: [Federated Search Provider Catalog](KEYWORD_SEARCH_PROVIDER_CATALOG.md).
