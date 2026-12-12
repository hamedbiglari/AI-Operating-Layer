# AIOL public website: Google Search readiness review

**Review date:** 2026-12-07  
**Branch reviewed:** ChatGPT, commit b975a31c4ecc559fc02a1a6f5814677abcf2801e  
**Scope:** public static website, its SEO build scripts, English/Persian page structure, download pages, structured data, crawl files, and release-time measurement. The private dashboard and application backends were not treated as public search pages.

## What this review establishes

The live repository tree contains 20 HTML files under website/: 19 public-site pages and a dashboard snapshot that is marked noindex. The 19 pages have titles, descriptions, one H1 each, and parseable JSON-LD. The 404 and chat pages are intentionally noindex. No Persian page counterparts were present in the reviewed branch.

Before the prepared build is run with a real domain, the public pages have no canonical links, the repository has no production robots.txt or sitemap.xml, and the homepage uses the reserved .example hostname in social metadata and JSON-LD. Its declared Open Graph JPEG and Organization logo paths do not exist in the website tree. The old SEO scripts reference files and routes that are absent from the current website tree; for example, the minifier targets site.js/site.min.js while current pages load site.js, and the old verifier assumes canonical, sitemap, robots, fa/, and generated files already exist.

The homepage's SoftwareApplication node has no offer price or real review/rating. The prepared production configurator removes that node rather than manufacturing commercial or review data. Its WebPage points to the existing Organization entity, and the logo/social image URLs are changed to files that actually exist. The configurator does not add a LocalBusiness node or invent address/contact fields.

## Changes prepared

1. **Production domain gate:** SEO publishing requires an HTTPS origin supplied by the owner; no domain is inferred. The configurator updates existing references, creates canonical and Open Graph URLs, generates an XML sitemap and a permissive robots file, and excludes noindex/error pages from the sitemap.
2. **Language alternates:** hreflang pairs are created only where both English and Persian pages actually exist. The current English-only site does not receive fictitious Persian URLs.
3. **Current-tree build:** the obsolete minifier and file fingerprint code has been removed from the proposed build flow. It now targets current assets and separates local preview preparation from production metadata generation.
4. **Static readiness audit:** the checker validates indexable page metadata and headings, canonical URLs, JSON-LD syntax, local references, image alt attributes, sitemap membership, robots-to-sitemap wiring, and any declared language alternate targets. It does not claim that syntax-valid schema qualifies for a Google rich result.
5. **Optional AI-crawler files:** the generated llms.txt and llms-full.txt are labeled as optional discovery aids. They are not represented as Google ranking signals.
6. **Breadcrumb generation:** the script reads the page's actual BreadcrumbList, resolves local paths without depending on an already-present canonical tag, skips pages without a valid breadcrumb trail, and keeps 404 pages out of structured breadcrumb data.

## Priority after a real domain is available

| Priority | Work | Acceptance evidence |
|---|---|---|
| P0 | Configure DNS, HTTPS, and one preferred host; run the domain-aware build | All indexable canonicals use that HTTPS origin; HTTP and alternate-host redirects are observed |
| P0 | Deploy and inspect crawl files | robots.txt loads and references the sitemap; sitemap lists exactly the indexable page URLs |
| P1 | Verify Search Console property and inspect key URLs | URL Inspection reports crawl/indexing state; sitemap processing has no unexpected exclusions |
| P1 | Review each page for distinct, useful, source-backed information and clear next steps | Human editorial review confirms each page serves a distinct query and makes supportable product claims |
| P1 | Replace plain-text article references with direct primary-source links where available | Each cited reference points to the named paper/site; uncertain or abstract-only claims stay clearly qualified |
| P2 | Measure real-user Core Web Vitals and mobile rendering | Search Console field data and page-level checks show LCP ≤ 2.5 s, INP ≤ 200 ms, CLS ≤ 0.1 where data is available |
| P2 | Add Persian pages only after accurate translations exist | Each translated pair is complete, linked both ways, self-canonical, and has correct lang and hreflang values |
| P3 | Add structured data only where the visible page and current Google feature requirements support it | Rich Results Test and Search Console show no structured-data errors; no fake ratings, pricing, or local-business claims |

## Limits

This is a source review, not a live crawl. There is no confirmed domain, DNS/TLS endpoint, Search Console property, Googlebot log, field Core Web Vitals data, or deployment target to inspect. Page content was checked for technical structure, but a full subject-matter review and external source-by-source fact check remain separate editorial work. The proposed static audit does not replace Google's URL Inspection, Rich Results Test, Search Console, or real-device performance measurements. No tests or deployment were run.

Google does not promise a particular rank, including first place. Search Essentials emphasize helpful, reliable, people-first content and crawlable links; there is no special word-count target. Google's current AI Search documentation says ordinary SEO best practices still apply and rejects special AEO/GEO shortcuts. The site should be made eligible to crawl and index, then improved from Search Console evidence and useful original content.

## Official sources

- Google Search Essentials: https://developers.google.com/search/docs/essentials
- Google SEO Starter Guide: https://developers.google.com/search/docs/fundamentals/seo-starter-guide
- Creating helpful, reliable, people-first content: https://developers.google.com/search/docs/fundamentals/creating-helpful-content
- AI features and your website: https://developers.google.com/search/docs/appearance/ai-features
- Localized versions and hreflang: https://developers.google.com/search/docs/specialty/international/localized-versions
- Build and submit a sitemap: https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap
- Canonicalization: https://developers.google.com/search/docs/crawling-indexing/consolidate-duplicate-urls
- Core Web Vitals: https://developers.google.com/search/docs/appearance/core-web-vitals
- Software app structured data: https://developers.google.com/search/docs/appearance/structured-data/software-app
