# AI Operating Layer website

## Local preview

From the repository root in Windows PowerShell, run:

    py -3 -m http.server 8000 --bind 127.0.0.1 --directory website

On macOS or Linux, use python3 in place of py -3.

Open http://127.0.0.1:8000/. The public website uses the files under website/; the dashboard snapshot is at website/web-app/.

## Prepare a production build

The site has no confirmed public domain yet. Keep the placeholder out of production. Once the real HTTPS origin is registered and points to the host, run:

In Windows PowerShell, replace the example value with the registered HTTPS origin, then run:

    $env:REAL_HTTPS_ORIGIN = 'https://<registered-domain>'
    py -3 -I tools/build_site.py website --domain $env:REAL_HTTPS_ORIGIN
    py -3 -I tools/check_seo.py website --require-production-domain

On macOS or Linux:

    export REAL_HTTPS_ORIGIN='https://<registered-domain>'
    python3 -I tools/build_site.py website --domain "$REAL_HTTPS_ORIGIN"
    python3 -I tools/check_seo.py website --require-production-domain

build_site.py uses only Python's standard library. It configures one canonical URL for each indexable page, generates sitemap.xml and robots.txt, adds reciprocal hreflang links only when translated page pairs exist, refreshes the visible breadcrumbs, and rebuilds the optional llms.txt files. It does not invent a business address, ratings, prices, app releases, or a Persian translation.

The domain must be the site's HTTPS origin only, without a path, query, port, or fragment. Choose one public host (www or apex) and configure the hosting provider to redirect the other host and HTTP traffic to it. Do not deploy the example domain.

## Release checks

The source audit checks page titles and descriptions, one H1 per indexable page, canonical consistency, JSON-LD parsing, image alt attributes, local links, the sitemap, robots reference, and translation targets. It cannot verify DNS, TLS, redirects, Google indexing, rich-result eligibility, or field performance.

After deployment, verify the host in Google Search Console, inspect important URLs, submit the sitemap, and review Search Console's Core Web Vitals report. llms.txt is an optional file for some AI crawlers; it is not a Google ranking requirement. No build command can guarantee a search position.

Edit the homepage download section in index.html, platform pages and screenshots under downloads/, and shared styles/scripts under assets/.

## Official client downloads

The Windows, macOS, Android, and iOS download pages read the public Cloud Core
`GET /api/v1/clients/config` release list. A page links only an `AVAILABLE`
release with a valid HTTPS URL. Preview, missing, and malformed releases stay
unavailable. Cloud Core publishes release state through its existing
`CLIENT_RELEASES_JSON` setting; this candidate does not set or change it.
The local `downloads/releases.json` remains an unpublished historical preview
manifest and is not an authority for official downloads.

The website and native clients authenticate against the same Cloud Core account
system. Browser sign-in uses an emailed code and an HttpOnly refresh cookie;
native clients use the native session endpoint and the operating system's
credential store. The website API origin can be supplied by the existing
`window.AIOL_SITE.api` setting or `aiol-api-base` meta tag; a blank value uses
same-origin `/api/v1` routes.

For deployment, configure exact website/dashboard CORS origins and browser
credentials on Cloud Core. Prefer a same-site HTTPS website/API deployment so
the strict session cookie works. This checkpoint does not assign a production
host, publish release URLs, or change any provider setting.
