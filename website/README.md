# AI Operating Layer website

Run `python -m http.server 8000 --bind 127.0.0.1 --directory website` from the repository root and open `http://127.0.0.1:8000/`.

`index.html` is the public homepage. The English pages, embedded assets and dashboard snapshot came from `aiol-website-preview_dark.html`. The shared public site stylesheet and script are in `assets/`. The dashboard snapshot keeps the preview's existing dashboard links working. Edit the project dashboard through its own source in `visual-harness/`.

Edit the homepage download section in `index.html` and the platform pages and screenshots under `downloads/`. Public site navigation uses `assets/css/download-menu.css`. The platform pages display release availability until verified installer or store URLs are supplied.

## Cloud Core connection

The website chat and the official Windows, macOS, Android and iOS apps authenticate against the same Cloud Core account system. The browser uses the emailed sign-in code and an HttpOnly refresh cookie; native apps use the native session endpoint and the operating system's secure credential store. Both use the same account and conversation APIs.

Configure the website's API origin once in `assets/js/site.js` or before it loads as `window.AIOL_SITE = { api: "https://<core-host>", org: "<published-workspace-slug>" }`. The equivalent HTML meta tags are `aiol-api-base` and `aiol-org-slug`. The API value is an HTTPS origin without a path; `/api/v1` is added by the website. Leaving it blank keeps chat and download requests on same-origin `/api/v1` routes; the public blog/newsletter integrations stay static until both values are configured.

The platform download pages request the public `GET /api/v1/clients/config` manifest. They show a download link only for an `AVAILABLE` release with a valid HTTPS URL. Cloud Core must publish those URLs through `CLIENT_RELEASES_JSON`; preview, upcoming, missing and malformed releases remain unavailable. Official client packages must be built with `AIOL_API_BASE_URL=https://<core-host>/api/v1` so their compiled API URL and Content Security Policy point to the same deployment.

For production, set `CORS_ALLOWED_ORIGINS` to the exact website and dashboard origins and enable `CORS_ALLOW_CREDENTIALS=true` for browser session refresh. The session cookie defaults to `SameSite=Strict`, so prefer a same-site website/API deployment (for example, sibling subdomains). Serve both over HTTPS and publish only verified release URLs. The repository currently has no production API hostname or release URLs configured, so actual sign-in, downloads, CORS and deployment availability still require the operator's production values and later runtime verification.
