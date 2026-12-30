# Dashboard and visual harness reconciliation

**Release approval is blocked.** Comparison base is `3500597c080ee1a0a6924dd56eb950655892e7ec` with the owner?s six-digit OTP feedback change.

## Feature provenance

- Website authentication uses a server-issued challenge, expiry, attempt limits, resend and cookie sessions. Keep that implementation and the existing eight-digit signup path. The live Chromium rerun exercised OTP and publication against disposable PostgreSQL, Redis and SMTP. It pins OTP feedback SHA-256 `44a837ed768ea6ff81fc81e0432b8d898d4b9f97611c4e495d39505086ec5f31`.
- Website finance uses the separate `admin-finance.js` entry point, including finance requests, coupons and mail administration. The harness independently exercises wallet-directory permissions, legacy allocations, ledger review and commerce. Preserve the existing website finance implementation and verify the corresponding harness scenarios against the eventual web app.
- The harness also has its own fixture and API-backed authentication routes. Its standalone auth browser scenario is separate from the website?s server-backed cookie-session acceptance.
- Harness administration adds the organization directory and a reusable user-detail screen. `e2e/admin.js` checks platform-admin reads, search, grants and session actions with a mocked API. Website user fixture IDs `admin-user-u1` through `admin-user-u5` need an explicit migration decision if replaced by the reusable renderer.
- Harness Device Intelligence includes installation list/detail/revoke and localized error states. `e2e/device-intelligence.js` checks its API contract with mocked responses. Verify role authorization and live responses before porting it.
- Harness Knowledge Detail uses a reusable renderer. The website has separate garlic, saffron, taranjebin and thyme routes plus newer authoring and web-search scripts. Preserve website authoring and the four hash routes while evaluating reuse of the harness detail rendering and review scenarios.
- Website Publication Integrity has a dedicated report and server-backed CSV. The harness research suite exercises result rendering and locale changes using mocked data. Keep both evidence paths.

## Screen inventory

The website declares 53 screens and the harness declares 47. The table compares complete section markup. Inline scripts, authorization, accessibility and live behavior require separate checks.

| Screen hash | Website and harness source |
| --- | --- |
| `#screen-access` | Different section markup |
| `#screen-add` | Different section markup |
| `#screen-admin-billing` | Different section markup |
| `#screen-admin-orgs` | Harness only |
| `#screen-admin-overview` | Different section markup |
| `#screen-admin-user-detail` | Harness only |
| `#screen-admin-user-u1` | Website only |
| `#screen-admin-user-u2` | Website only |
| `#screen-admin-user-u3` | Website only |
| `#screen-admin-user-u4` | Website only |
| `#screen-admin-user-u5` | Website only |
| `#screen-admin-users` | Different section markup |
| `#screen-ai-catalog` | Different section markup |
| `#screen-ai-center` | Different section markup |
| `#screen-ai-executions` | Different section markup |
| `#screen-analytics` | Different section markup |
| `#screen-chat` | Different section markup |
| `#screen-chat-settings` | Different section markup |
| `#screen-coverage` | Different section markup |
| `#screen-dashboard` | Different section markup |
| `#screen-detail` | Different section markup |
| `#screen-device-intel` | Harness only |
| `#screen-gap` | Different section markup |
| `#screen-inbox` | Same section markup |
| `#screen-integrity-report` | Website only |
| `#screen-knowledge` | Different section markup |
| `#screen-knowledge-detail` | Harness only |
| `#screen-knowledge-garlic` | Website only |
| `#screen-knowledge-saffron` | Website only |
| `#screen-knowledge-taranjebin` | Website only |
| `#screen-knowledge-thyme` | Website only |
| `#screen-login` | Different section markup |
| `#screen-login-code` | Different section markup |
| `#screen-matrix` | Different section markup |
| `#screen-memory` | Different section markup |
| `#screen-operations` | Different section markup |
| `#screen-payment` | Different section markup |
| `#screen-processing` | Different section markup |
| `#screen-product-garlic-oil-30ml` | Different section markup |
| `#screen-product-saffron-negin-5g` | Different section markup |
| `#screen-product-taranjebin-grade-a` | Different section markup |
| `#screen-products` | Different section markup |
| `#screen-provenance` | Different section markup |
| `#screen-publications` | Different section markup |
| `#screen-research` | Different section markup |
| `#screen-settings` | Different section markup |
| `#screen-signup` | Different section markup |
| `#screen-site-blog` | Different section markup |
| `#screen-site-sections` | Different section markup |
| `#screen-site-subscribers` | Different section markup |
| `#screen-sources` | Different section markup |
| `#screen-states` | Same section markup |
| `#screen-statistics` | Same section markup |
| `#screen-traffic` | Same section markup |
| `#screen-transactions` | Different section markup |
| `#screen-visibility` | Different section markup |
| `#screen-visibility-detail` | Different section markup |

## API dependency differences

These are route-like string literals found in the interface sources and website modules. Dynamic segments, single-segment paths, concatenated URLs and runtime calls require inspection of the named feature tests and API handlers.

| Website only | Harness only |
| --- | --- |
| `/admin/billing/coupons` | `/admin/grant` |
| `/admin/billing/finance-requests` | `/admin/organizations` |
| `/admin/billing/organizations` | `/ai-center/models` |
| `/admin/email/campaigns` | `/api/v1/auth` |
| `/admin/email/outbox` | `/api/v1/auth/signup/verify` |
| `/api/v1/admin/support/users` | `/api/v1/devices/admin` |
| `/api/v1/auth/login-code/request` | `/api/v1/sources/export.csv` |
| `/api/v1/auth/session` | `/auth/me` |
| `/api/v1/auth/session/persistence` | `/billing/payments` |
| `/api/v1/auth/session/refresh` | `/billing/wallet/ledger/export/preview` |
| `/api/v1/auth/signup/session/verify` | `/billing/wallet/renewal/check` |
| `/api/v1/demand/import/gsc-export` | `/demand/import/gsc-export` |
| `/api/v1/sources` | `/graph-versions/compare` |
| `/api/v1/users/me/backup.zip` | `/knowledge/overview` |
| `/api/v1/users/me/backup/restore` | `/relationships/audit/summary` |
| `/backup/restore` | `/relationships/nodes` |
| `/billing/usage` | `/relationships/nodes/search` |
| `/billing/wallet/coupons/quote` | `/relationships/paths` |
| `/chat/config` | `/relationships/views` |
| `/dashboard/admin-finance.js` | `/research/sources/summaries` |
| `/dashboard/knowledge-authoring.js` | `/sources/overview` |
| `/dashboard/knowledge-web-search.js` | `/telemetry/agents` |
| `/documents/ingestion-jobs` | `/users/me` |
| `/knowledge-web-search/provider` | `/users/me/email-change-request` |
| `/knowledge-web-search/provider/credential` | `/users/me/email-change-verify` |
| `/knowledge-web-search/provider/test` | `/visibility/summary` |
| `/knowledge-web-search/refresh` |  |
| `/knowledge-web-search/runs` |  |
| `/knowledge-web-search/schedules` |  |
| `/relationships/predicates` |  |
| `/sources/processing-report` |  |
| `/users/me/marketing-preferences` |  |
| `/users/me/profile` |  |
| `/visibility/projects` |  |

## Shared code and rename dependencies

- The auth background canvas is the only byte-identical nonempty inline script block across both pages. It is a candidate for extraction if the harness can still open from disk and the website can serve it from either URL. Support and admin implementations need behavioral comparisons before they share code.
- The rename must cover links in website pages and `website/assets/js/site.js`, same-directory imports and audio, absolute script URLs in the dashboard, browser URLs in `visual-harness/e2e/auth-otp-live.mjs`, and the dashboard exclusions in `tools/build_llms.py`, `tools/check_seo.py` and `tools/configure_site.py`.
- Compatibility must preserve query parameters and screen hashes on existing `/dashboard/` links. Cloud Core's `/api/v1/dashboard/summary` is a backend route, separate from the static page and its directory name. Check the static deployment bundle and refresh release checksums with the rename.

## Gate evidence

- The local recovery archive contains both interface trees, copies of the four pre-existing worktree edits, binary index and worktree patches, and the base SHA. The backup is under `D:/AIOL/Backups/AIOL-Web-Reconciliation-20261229-3500597`. All 93 files restored from `interfaces.tar`. The archive SHA-256 is `2164618aa12cd91f534d61cc26ec0a48128d506202ac96b0838a18afff9dbb04`. The copied worktree edits matched their original hashes.
- Chromium fixture commands `node visual-harness/e2e/{admin,device-intelligence,knowledge-detail,research,commerce,wallet-ledger-review}.js` each exited 0 with the local Playwright Chromium executable. These tests establish harness behavior with mocks or fixtures.
- The copied live runner `python run.py live` exited 0 with API health 200 and seven passing OTP and publication groups. It used a fresh Docker network and disposable PostgreSQL, Redis and SMTP. The earlier attempts exited 1 because the Docker subnet overlapped or the default address pool was exhausted.
- The current-backend administration rerun `python admin-current/run.py live` exited 0 with API health 200. It verified that the tenant owner could not read platform users, overview or wallets, and that the platform administrator could load the live two-tenant user directory and overview. Live finance operations, device administration, knowledge changes and research workflows remain open.
- `node visual-harness/check.js` exited 0 with all 33 checks passing after the relationship paths and review transitions switched from arrows to localized text.
- The official visual measurement command `node visual-harness/measure.js` exited 2 because Puppeteer was unavailable. A copied measurement script adapted to the installed Playwright Chromium exited 0 across 144 screen, locale, theme and width combinations. The screenshot review remains open.
- `node visual-harness/e2e/auth.js`, `node visual-harness/e2e/auth-website.js`, `node visual-harness/e2e/knowledge-detail.js`, the Persian and source-character checks, and `node --check website/dashboard/otp-feedback.js` exited 0.
- `python -B scripts/graphify/build.py` exited 0 on a Git archive of `3500597` with the hashed worktree overlay listed in `graph-current-overlay.json`. The new Graphify snapshot in the recovery directory has 22,000 unique nodes and 74,378 resolved edges. Both frontend entry points and this inventory appear in the graph. The source receipt covers the snapshot before the final test evidence was appended here.

Keep the directory rename, compatibility routing, shared-component extraction and packaging changes gated until the live parity gaps are closed.

The balance dry run selected `codex:gpt-5.6-terra` at medium effort for direct execution and made zero model calls. The execution attempt exited 1 because the signed-in CLI could not find its Codex home. Work continued in the active session.
