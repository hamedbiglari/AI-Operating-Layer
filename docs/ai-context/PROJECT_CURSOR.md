# AIOL Project Cursor — Cross-Agent Continuity

**Last updated:** 2026-12-29 (Asia/Tehran)
**Purpose:** the short, current handoff for Codex and Claude. This file records the latest known work and must be updated at each meaningful handoff. It does not replace the historical memory, debt register, ADRs, or phase gates.

## Shared Graphify

- The application graph receipt identifies source commit `71305f1faa503c22e0b9d9ca0ff37af5546411de` and Git tree `3671740d4fcce712777420597816b3584974dfed`. The verified Windows graph contains 19,627 nodes and 72,006 edges. All 1,656 referenced source paths resolve in the declared application tree. Duplicate IDs and unresolved endpoints are both zero.
- Configure coding clients with the same graph and primary checkout using the [portable Graphify guide](../portable/GRAPHIFY.md). Use the Graphify Actions workflow and its artifact receipt to verify the hosted build. Refresh explicitly from an approved Git revision when application source changes.
- Legacy gateway releases and archived navigation state remain recovery assets. Verify local provider startup separately on each installation.

## Start every continuation here

The strict continuation ledger is at [strict-checkpoint-ledger.json](../../release-artifacts/verification/strict-checkpoint-ledger.json). The launcher previously still selected `native-auth-ux-20261229`; its path now selects the hash-checked `native-login-design-20261229` candidate. The preview API, Web App and inbox returned HTTP 200. The packaged WebView2 sign-in passed forward and reverse traversal of five initial controls in a separate profile. Remaining interactive scenarios and independent cross-surface acceptance are open. The complete authoritative 46-section directive was not found in the checkpoint sources inspected.

The normal Windows Owner Preview launcher now uses `native-login-design-20261229`. Both password logins and standard-user email-code login passed in the packaged redesign. See [visual and runtime acceptance](../../release-artifacts/verification/NATIVE_LOGIN_DESIGN_CHECKPOINT.md). Owner visual approval is pending.

Windows Owner Preview password sign-in now passes actual WebView2 interaction for both accounts, including role checks and session restoration. The normal launcher uses `native-signin-p0-20261229`. See [P0 checkpoint](../../release-artifacts/verification/NATIVE_SIGNIN_P0_CHECKPOINT.md) for executable provenance, screenshots, portable automation and the remaining acceptance gates.

Owner Preview now serves the actual Web App on the isolated API origin. The Windows window opened, Chrome OTP and role checks passed for both preview accounts, and 86 pinned backend tests passed. Native UI acceptance remains open. See [Owner Access checkpoint](../../release-artifacts/verification/OWNER_ACCESS_CHECKPOINT.md).

## Windows installer and publication-provider continuation

- The pinned NSIS template validates registered installations before restoring paths or invoking upgrade logic. Nine discovery checks and five test-identity lifecycle checks passed. Fresh unsigned Windows candidates are recorded in [the new manifest](../../release-artifacts/manifests/windows-discovery.json). Production runtime is pending.
- The 28-test pinned publication-provider batch exercised 20 statements and 11 branches absent from the previous full suite. The measured union leaves 379 statements and 277 branches. See the [continuation checkpoint](../../release-artifacts/verification/CONTINUATION.md).

## Release acceptance continuation

- The backend coverage receipt matches 1,227 current source hashes. Six shards passed 6,986 tests. Raw coverage is 37,943/38,342 statements and 9,284/9,572 branches.
- The NSIS production test-path override was removed in the shared source and regenerated Windows export. The Windows stale-uninstaller check and all isolated runtime acceptance gates remain open.
- See [release continuation](../../release-artifacts/verification/CONTINUATION.md) for the recovery overlay, installer investigation, build evidence, uncovered-point inventory and remaining acceptance gates.

## Dashboard reconciliation — 2026-12-29

- `integration/aiol-final-20261228` is based on `3500597c080ee1a0a6924dd56eb950655892e7ec`. The working-tree OTP animation uses the confirmed six-digit preview geometry with the server-backed login and existing eight-digit signup. The preview and prior master dashboard are backed up. No branch was published.
- The direct master Chromium run passed all seven OTP and publication browser groups on disposable PostgreSQL, Redis and SMTP. The receipt records the exact working-tree animation hash. The dashboard comparison covers historical Git objects, local workspaces and recovery ZIPs. Full feature acceptance and release approval remain open.
- Continue from `D:/AIOL/consolidation-continuation-20261229/dashboard-reconciliation-3500597/REPORT.md` and the feature inventory there. The pre-reconciliation release checkpoint remains at `D:/AIOL/consolidation-continuation-20261229/final-resume-4e31f45/CHECKPOINT.md`.

- The dashboard/harness parity inventory and verification gates are recorded in [Web app reconciliation](../project-closure/WEB_APP_RECONCILIATION_2026-12-29.md). The latest disposable Chromium rerun passed OTP and publication. Harness fixture coverage does not close live parity for finance, administration, knowledge, and research. The directory rename and release approval remain gated.

## Canonical AIOL branding — 2026-12-29

- The final owner-approved logo is `frontend/brand/aiol-logo.svg` (SHA-256 `D31738134967E4CCE082D4554206846FC8D9783DFF83F44A4A4A40DE4E869C10`), confirmed by ADR-105 amendment 3. Shared-client, website-downloads, and visual-harness SVGs are generated byte-identical projections.
- `apps/shared/scripts/generate-brand-icons.mjs` uses pinned Tauri CLI 2.12.4 and `src-tauri/brand-icon.json` to generate ICO/PNG/ICNS, Android, iOS and Windows tile resources. `npm run check:icons`, 47 shared-client tests, and `node scripts/export-platforms.mjs --check` pass. Icon manifest and hashes are at `release-artifacts/manifests/brand-icons.json`.
- Dashboard and harness login/signup/OTP lockups and favicons now reference generated copies of the canonical SVG; inline duplicate logo markup was removed. Actual installed Windows icon screenshots and runtime verification remain blocked pending an authorized isolated Windows environment. Fresh final release packages and website OTP browser parity remain open.
- Updated Windows x64 build: EXE and NSIS setup rebuilt successfully and their associated icons extracted for inspection; both are unsigned and use development loopback config. MSI failed in WiX `light.exe` with LGHT0217 because Windows Installer service access is unavailable. Candidate manifest: `release-artifacts/manifests/windows-branding-candidate-20261229.json`.

## Native sign-up continuation — 2026-12-29

- The shared native login screen now includes Sign Up while retaining password login and six-digit OTP login. Registration uses the existing eight-digit signup code contract. Its verified native session stores the refresh secret in the existing platform secure vault. The UI, session and English/Persian strings were exported to Windows, macOS, Android and iOS from `apps/shared`.
- `apps/shared` passed 48/48 tests after export. Python syntax compilation passed for the new backend endpoint. Backend route tests are present but could not run because the available Python 3.13 environment lacks `pytest` and `pydantic_settings`; no packages or database were touched.
- Fresh unsigned Windows x64 executable and NSIS candidate built from the current working tree are at `release-artifacts/windows/native-signup-candidate-20261229/`. This candidate uses development loopback configuration, has no MSI, and has no installer/runtime acceptance. Hashes and source input hashes are in `release-artifacts/manifests/native-signup-candidate-20261229.json`.
- Password recovery APIs, real backend signup acceptance, native UI runtime acceptance, website/harness shared auth extraction, production API configuration and all previously listed release gates remain open. Details: [native sign-up continuation](../project-closure/NATIVE_SIGNUP_2026-12-29.md).

## Wallet release continuation — 2026-12-29

- On integration/aiol-final-20261228 at 4e31f45, the uncommitted billing change passed the saved wallet concurrency API acceptance. A fresh throwaway PostgreSQL 16 container migrated through 0116 and the concurrent run recorded one capture, one settlement charge, competing reservation statuses 201 and 402, and cross-tenant isolation. The four focused billing and wallet modules passed 38 tests. The test containers and private network were removed after the run.
- The pinned backend receipt for b654a30 was recomputed and matched the saved receipt. It covers the predecessor application. The current billing change has focused runtime evidence.
- Continue from `D:/AIOL/consolidation-continuation-20261229/CHECKPOINT-4e31f45.md` and its task ledger. The last staged Android build failed because Build Tools 36.0.0 was missing. Product and historical reconciliation, native runtime, independent backup, and the final candidate's backend, Graphify, recovery, and hosted checks are open.

## Final consolidation — 2026-12-28

- Continue in the independent clone at D:/AIOL/AIOL-MASTER on integration/aiol-final-20261228. The integration source commit consolidates coverage and feature recovery on GitHub integration parent fe344b9296b1788bda266924ece0d6edfa6bc6b5, which includes the protected main baseline.
- Authoritative local reconciliation, acceptance, and recovery records are under D:/AIOL/consolidation-release-20261228. Check RELEASE-REPORT.md, FILE-PROVENANCE.csv, ACCEPTANCE.md, GITHUB-INTEGRATION.md, CLEANUP.csv, and the Graphify SOURCE.json before resuming.
- The earlier isolated coverage receipt recorded 6,726 passing tests, 99.5966% line coverage, and 99.4545% branch coverage. Use the acceptance report for current results. Preserve the historical acceptance evidence and defer coverage optimization.
- Keep the remote main branch and old workspaces intact. Review branch checks, provenance, Windows runtime evidence, and the remaining feature traceability gaps before seeking merge or cleanup authorization.

## Historical consolidation checkpoint — 2026-12-27

- Continue in `D:\AIOL\AIOL-CONSOLIDATION-20261226` on `consolidation/preserve-20261226` at base commit `b77b8a3c7bbe962923e85d746221773984a6cf2f`. Preserve all current tracked and untracked changes; do not reset, stash, delete, push, merge, or restart Coverage Controller V2.
- Current evidence and exact recovery locations are in `D:\AIOL\consolidation-evidence-20261226\STATUS.md`, `component-source-map.csv`, `47-section-traceability.csv`, `ci-python-differences-premerge.csv`, and `controller-754-function-reconciliation.csv`. The standalone original 47-section prompt text has not been located; do not invent its missing sections.
- C: recovery has the initial consolidated checkpoint, Git bundle, controller copy, and hashed deltas 01–15. A separate restored application under `D:\AIOL\restore-test\consolidation-20261226` passed the 14 focused source integrity, tenant isolation, and federated gap tests after those deltas. The restored controller under `D:\AIOL\restore-test\controller-v2-20261226` passed 37,864 file hashes, 754-task checkpoint identity, and 517 referenced test and coverage hashes. C: and D: are partitions of the same physical disk.
- The live eight-digit login keeps the `/auth/session` HttpOnly-cookie flow. CI success and failure feedback was adapted into `website/dashboard/otp-feedback.js` using the original user-provided MP3 files. `visual-harness/e2e/auth-website.js` passed in consolidation and restored workspaces with mocked API and screenshot checks. Live cookie integration and reduced-motion review remain open.
- CI source-processing report and dashboard integration are merged. Focused consolidated tests passed 13/13 and a separate federated privacy test passed 1/1. A full diagnostic pass first failed from Windows pytest temporary-path length; a rerun with short `--basetemp` is in progress. Do not call the combined suite or coverage verified from these focused results.
- The master gate is open. `D:\AIOL\AIOL-MASTER` has not been created, KPAIE has not started, and no original directory is a removal candidate. The owner prohibits deletion, controller restart, production DB changes, push, main merge, and deployment.

For December 1–10 mobile work, start with [the mobile handoff](MOBILE_HANDOFF_FA.md) on `handoff/mobile-2026-12-01`. It includes the current test evidence and the laptop verification queue.

1. Run `git status --short`, `git branch --show-current`, and `git rev-parse HEAD` from the repository root. Preserve all existing changes.
2. Compare the result with this cursor. The values below are a checkpoint, not a reason to reset, stash, or reject newer work.
3. Read only the relevant diff, source, test, and `docs/ai-context/AIOL_MEMORY.md` sections. For graph work, follow `AGENTS.md` Graphify guidance and the owner’s graph requirements.
4. Before ending a session, update this cursor with verified facts, files touched, checks run, blockers, and the next exact action. Never record a user-pasted result as if this session ran it; identify it as owner-reported evidence.

## Public website SEO — implementation handoff (2026-12-08)

- Source review started from ChatGPT commit b975a31c4ecc559fc02a1a6f5814677abcf2801e. The site has no confirmed public domain; the owner explicitly asked to prepare code without one.
- Updated tools/configure_site.py, tools/build_site.py, tools/build_llms.py, tools/crumbs.py, tools/check_seo.py, website/README.md, and added docs/seo/2026-12-07-google-seo-review.md.
- Production metadata generation requires the real HTTPS origin. It builds canonical URLs, sitemap.xml, robots.txt, and reciprocal hreflang only for existing language pairs; it does not invent local-business, price, review, app-release, or translated-page facts.
- Static syntax parsing of the five Python scripts passed in Python 3.12. No project tests, CI, deployment, Search Console, or real-user performance checks were run.
- Blocker: no public domain, DNS/TLS endpoint, Search Console property, or field Core Web Vitals data exists for this task.
- Next action: after the owner registers the domain, set $env:REAL_HTTPS_ORIGIN in Windows PowerShell (or export REAL_HTTPS_ORIGIN on macOS/Linux), run the domain-aware build and production SEO checker as documented in website/README.md, then perform project tests and live Search Console checks when available.

## Vacation support assistant — current handoff (2026-12-07)

- Backend commit `d795a5cb69180ff645c5f6b4154f3efb4b7c5742` is published on `ChatGPT`. It moves freeform vacation replies to Celery, uses the metered invocation boundary, records a pending transcript message, and falls back to human support on stale turns or failures.
- Files changed: `cloud-core/app/api/v1/support.py`, `cloud-core/app/services/support_dialogue.py`, and `cloud-core/app/workers/tasks.py`. No schema/migration change. User/admin message, ticket, and chat delete/close authorization code was not changed.
- Static checks in this session: Python AST parse for the three changed modules passed; `node --check` for the prepared support-inbox script passed. No project tests, database migrations, or browser checks were run, per the owner’s laptop-test plan.
- GitHub Actions for the backend commit failed on attempts 1 and 2: Backend CI #523 and WordPress plugin CI #372. All jobs reported zero steps, zero billable milliseconds, and their logs returned BlobNotFound. Parent-commit runs #521 and #370 showed the same failure pattern. The exact Actions failure cause is unavailable; do not treat these runs as evidence that code tests passed or failed.
- The bilingual dashboard notice and pending-message refresh diff is prepared in the current scratch workspace but is not on the branch. Per the CI-first gate, submit it only after Actions executes and backend CI passes.
- Next action: diagnose why GitHub Actions jobs do not start and obtain an actual run with step output; then fix any reported code failures and publish the dashboard change as a separate commit. Laptop runtime and browser tests remain for the owner’s later verification.

## Repository checkpoint

- **Repository:** `C:\Users\Hamed\Downloads\AI-Operating-Layer-RESTORED`
- **Branch at checkpoint:** `ChatGPT`
- **Local HEAD observed on 2026-11-28:** `77585bf984264ca77ab23226c11bd376858d7d81`. This local branch is not a clean mirror of the remote PR branch.
- **Working tree:** already has multiple modifications and untracked paths. Do not clean, stage, commit, or push without explicit direction. Re-read live status before acting.

## Device setup and continuity preparation

On 2026-11-28, added a versioned setup manifest, a PowerShell bootstrapper, baseline lock capture/verification, and a private bundle exporter/restorer for global skills plus the local agent-auto-router working tree (excluding its `.git` database). The script defaults to audit-only; installation/export/restore require explicit switches. It does not migrate account sessions, tokens, local memory databases, or personal settings. Codex plugins/MCP connections still require account-specific setup and review.

- Guide: `docs/ai-context/NEW_LAPTOP_SETUP.md`
- Bootstrap: `scripts/setup/setup-aiol-agents.ps1`
- Manifest: `scripts/setup/aiol-agent-manifest.json`
- Source-laptop baseline was captured and verified by this session using Windows PowerShell 5.1. It records 13 tools, 38 skill trees, and one portable project asset. `-VerifyBaseline` passed.
- The owner ran `-ExportSkillBundle` successfully on the source laptop. Reported archive SHA-256: `1830823d5d8e5378401df70260a2ed3e4ff41234fb9ea9bf17b378b63a5b9918`. The lock now contains the same checksum. Archive is private and outside Git; its contents were not independently reopened in this session.
- The PowerShell 5.1 bootstrap was fixed to capture native stderr without treating non-fatal warnings as terminating errors, use `.cmd` shims instead of npm-generated `.ps1` wrappers, refine secret scanning to avoid matching code references such as `window.__IMPECCABLE_TOKEN__`, and keep staging paths short enough for Windows path limits.
- `-CaptureBaseline` and `-VerifyBaseline` passed under Windows PowerShell `5.1.26100.9818`; manifest/lock parse and script parser checks passed. The owner-reported bundle export completed successfully and its SHA matched the lock.
- Added `docs/ai-context/START_HERE_NEW_LAPTOP_FA.md` and linked it from `NEW_LAPTOP_SETUP.md`. Both files exist on the GitHub `ChatGPT` branch. The local `NEW_LAPTOP_SETUP.md` blob matches remote. The local Persian start guide differs only by the final blank-line/newline representation; its content is already on the PR. Never add the private ZIP.
- GitHub PR #9 (`chore: add reproducible Codex and Claude setup kit`) remains open from `ChatGPT` to `main`. GitHub Actions associated with commit `690ace719f46f3e214f61ad15cbb3d81aefd352b` reported Backend CI and WordPress plugin CI success. This verifies those runs, not necessarily any later branch head.
- Root instructions now point future sessions to this cursor.
- No package installation, project test suite, database, or external service was run for this setup-kit work.
- This setup work adds no database or API changes.

When a baseline lock exists, package versions are requested explicitly and unsupported locked versions fail rather than silently upgrading. The private bundle keeps exact skill/router file hashes. A full operating-system image and sanitized personal Codex/Claude settings profile are still separate; do not claim byte-identical machine reconstruction. Re-authentication is required on the new device.

## Product objective

AIOL (Merchant AI Operating Layer / Knowledge-to-Commerce) turns dispersed sources into multilingual, evidence-linked knowledge, makes provenance and uncertainty visible, supports research and coverage workflows, and connects approved knowledge to commerce. The durable product decisions and long-range requirements are in `AIOL_MEMORY.md`, the master requirement ledger, ADRs, and owner-provided requirements. Do not replace those with this short cursor.

## Current feature thread — knowledge graphs per knowledge tree

The owner asked for an evidence-aware knowledge graph for each generated knowledge object/tree and dashboard controls to open and manage it. The detailed owner requirement was supplied in the conversation as `گراف.txt`; it defines graph data, provenance, interactions, security, accessibility, scale, and acceptance requirements. Locate the current copy/authoritative source before expanding scope; do not assume a UI graph alone completes the whole specification.

### Latest implementation state (reported, verify against live files)

- Knowledge detail screen has a lazy-loaded, per-object relationships graph. It requests scoped relations/entities only after the user expands it; the UI distinguishes relation status and evidence/source references and has Persian labels.
- Knowledge list/dashboard has a global graph explorer with pagination, relationship status, source references, and links to knowledge objects.
- Backend relationship lookup was changed to scope both node type and node ID; a regression test was added.
- The Knowledge-list browser E2E and Knowledge-detail browser E2E were reported by the owner as `ALL PASSED` on 2026-11-28. The gap browser E2E and locale E2E were also owner-reported passing earlier in this work thread.
- The owner ran `python -m pytest tests\test_relationships.py -q --maxfail=1 -p no:cacheprovider` from `cloud-core` after `alembic upgrade head` against a dedicated PostgreSQL/pgvector container with its data directory in tmpfs. Owner-reported result: **10 passed in 12.26s**, followed by the container name printed by `docker stop`. This is owner-reported runtime evidence, not a test executed in this session. The scope covers relationship routes including the same-UUID entity/knowledge-object regression, not the complete graph specification.

### Graph requirement comparison (2026-11-28)

Read the owner's `گراف.txt` specification (Scientific Knowledge Graph & Interactive Knowledge Explorer). Current implementation is a scoped relationship list, not the complete graph architecture. Verified from source: PostgreSQL `Relationship` has typed entity/knowledge-object endpoints, one optional `source_id`, confidence, active/disputed/deprecated status; the knowledge-specific dashboard loads a bounded first page of relationships and entities, and the global explorer pages organization relationships. The existing UI labels a source reference or missing source without treating a recorded edge as scientifically verified.

Open against the specification: independent multi-record edge provenance and exact document locations; controlled scientific predicate validation and causal evidence rules; separate origin, review, and evidence-status lifecycle; incremental source/claim/evidence ingestion into the graph; expandable node neighborhoods and knowledge-path discovery; graph version comparison and quality audits; a full node/edge detail view with evidence inspection; performance and scientific-quality measurements. No claim of these being complete is supported by the relationship tests.

This session added a **Load more relationships** control on knowledge detail: later pages append, failed pages retain earlier rows and can be retried; navigation resets the page state. The browser test adds a two-page failure/retry scenario. The owner reported `ALL PASSED` after running `node .\visual-harness\e2e\knowledge-detail.js` on the host. This is owner-reported verification, separate from the sandbox's earlier Edge launch failure. A subsequent change made each recorded `source_id` in both global and per-knowledge relationship lists link to the existing source-detail screen; this link has not yet been browser-verified. A source reference is still not evidence verification. Next: run the updated detail browser test and continue building an independent evidence/provenance inspection path.

Follow-up security review found that `create_relationship` tenant-checked both graph endpoints but did not tenant-check its optional `source_id`. The relationship service now resolves a supplied source within the caller's organization before inserting. A regression test checks that another tenant's source returns 404 without creating an edge, and that a same-tenant source succeeds. Added `scripts/test-relationship-isolated.ps1` for repeatable test execution with a uniquely named disposable pgvector container and tmpfs data directory; it restores process environment variables and stops only the container it started. PowerShell parsing, Python AST parsing, and scoped diff checks passed. The owner ran this script on their host and reported **11 passed in 14.90s**, with `RELATIONSHIP TESTS PASSED`. Docker API remains inaccessible from this sandbox. The owner then ran the updated `knowledge-list.js` browser test on the host and reported `ALL PASSED`, covering the global relationship source link. The updated `knowledge-detail.js` source-link assertion has not been owner-retested.

Graph evidence follow-up: added migration `0070_relationship_evidence`, a new `RelationshipEvidence` link using the existing `EvidenceRelation` enum, tenant-scoped list/create routes at `/relationships/{id}/evidence`, uniqueness per edge/evidence pair, and a regression test for same-tenant linking, cross-tenant denial, duplicate rejection, and preserving draft evidence status. This represents independently linked evidence; `Relationship.source_id` remains a separate source reference. The model import passed in the D-drive venv and `alembic heads` reported `0070 (head)`. The owner reran `.\scripts\test-relationship-isolated.ps1` on their host and reported **12 passed in 17.39s** and `RELATIONSHIP TESTS PASSED`; this is owner-reported runtime evidence. The DB link's security is enforced at the service level; database-level composite tenant foreign keys and review lifecycle remain open.

The per-knowledge relationship list now has an expandable evidence panel for each edge with an ID. Opening it lazily retrieves bounded link pages; selecting a finding retrieves its actual evidence status, summary, page when present, and a tenant-scoped source-detail link. It labels support and opposition independently and does not infer verification from the presence of a link. The browser mock covers a failed evidence request/retry and a draft opposing finding. JS syntax and scoped diff checks passed; the owner ran `node .\visual-harness\e2e\knowledge-detail.js` on the host and reported `ALL PASSED`.

The relationship-evidence API now also supports `PATCH /relationships/{relationship_id}/evidence/{link_id}` for authorized editors to correct a link's direction/notes, including explicit null notes; it checks the relationship and link's tenant and records an audit event. The regression test checks cross-tenant denial, corrected direction, and that the evidence review status stays draft. The owner reran the isolated relationship test script and reported **12 passed in 15.03s**. The knowledge-detail UI shows a role-gated evidence-direction editor and sends a PATCH with a visible success/failure state, leaving the evidence's review status unchanged; the browser mock exercised a failed edit followed by success, and the owner reported `ALL PASSED` for this version. UI attachment of new evidence is now implemented with role-gated controls, a candidate list, duplicate filtering for links already loaded, relation selection, clear partial-list disclosure, and POST retry/error handling; success explicitly says the evidence review status was not changed. Browser harness assertions cover visible linked/unlinked candidates, failed attachment retry, successful POST payload, appended relationship evidence, and viewer denial. These new assertions have not yet been run on the owner's host; do not describe them as passing until the output is received. Candidate selection currently requests the first 100 organization evidence records; add candidate-list pagination if real usage needs later records.

### Owner-reported browser checks

- `node .\visual-harness\e2e\knowledge-list.js` — `ALL PASSED` (owner pasted output after the pager/status selector correction).
- `node .\visual-harness\e2e\knowledge-detail.js` — `ALL PASSED` (owner pasted output).
- `node .\visual-harness\e2e\gap.js` — `ALL PASSED` (owner pasted output).
- `node .\visual-harness\e2e\product-locale.js` — `ALL PASSED` (owner pasted output).

These results are user-provided evidence, not executions by the next session. Re-run only if needed and follow current test/database safety instructions.

## Current working-tree paths at checkpoint

Tracked modifications observed:

```text
cloud-core/app/api/v1/knowledge.py
cloud-core/app/api/v1/website.py
cloud-core/app/services/relationship_service.py
cloud-core/tests/test_relationships.py
cloud-core/tests/test_website_management.py
visual-harness/e2e/gap.js
visual-harness/e2e/knowledge-detail.js
visual-harness/e2e/knowledge-list.js
visual-harness/i18n-coverage.js
visual-harness/index.html
```

Untracked paths observed included `visual-harness/e2e/knowledge-locale.js`, `visual-harness/e2e/product-locale.js`, `visual-harness/out/`, `cloud-core/graphify-out/`, `graphify-repository-wide/`, `agent-auto-router/`, `frontend/download-center/`, `plugins/`, `node_modules/`, `debug.log`, and other oddly named paths. The list may have changed; inspect live `git status --short` and preserve every path.

## Next exact actions

1. Verify the private ZIP on the source laptop with `Get-FileHash`; it should match the lock checksum. Keep a second encrypted backup location.
2. Before declaring the setup kit release-ready, test restore and `-VerifyBaseline` on a disposable Windows profile/device; do not overwrite differing existing skills.
3. Continue the knowledge-graph feature from the existing implementation. Local changes add node-type scoping to `list_relationships_for_node` and the same-UUID regression in `test_relationships.py`; these changes are uncommitted and differ from the remote `ChatGPT` branch. Preserve them.
4. Relationship regression: owner reported 10/10 passing against the disposable `aiol_graph_test` PostgreSQL database in a temporary container. Retest only when graph service behavior changes, and never against `aiol_postgres`. Local review found a single caller of `list_relationships_for_node` in `knowledge.py`, passing `GraphNodeType.KNOWLEDGE_OBJECT`; the type-scoped query checks both edge endpoints. Scoped `git -c core.whitespace=cr-at-eol diff --check` for these three files passed. The broader dashboard changes have not been validated by this scoped check.
5. Compare the implemented graph against `گراف.txt` and acceptance criteria; label each item `implemented`, `verified`, `open`, or `unknown`. Do not mark the overall feature complete from UI/browser checks alone.

## Governance and stale-document warning

- `ACTIVE_TASK.md`, `SESSION_HANDOFF.md`, and the opening of `CURRENT_STATE.md` have older dates and describe different branches/tasks. They are retained as historical records; they are not current proof of repository state.
- `ACTIVE_TASK.md` says Phase 13 verification is a gate and Phase 14 is locked. Respect that existing gate and do not silently declare later project phases accepted. The knowledge-graph thread is a feature request; resolve any phase-placement conflict against the master roadmap before labeling the phase complete.
- `AIOL_MEMORY.md` contains authoritative long-term decisions but also branch-specific historical checkpoints. Verify live Git and tests before reusing an old status claim.

## Session update template

```text
Date/time (Asia/Tehran):
Branch / HEAD:
Working-tree changes preserved:
Task and requirement IDs:
Files changed:
Checks actually run (command, exit, result):
Owner-reported checks (kept separate):
Database/API changes:
Open risks or blockers:
Next exact action:
```

## Latest session facts — 2026-11-28

- Local branch/HEAD observed: `ChatGPT` / `77585bf984264ca77ab23226c11bd376858d7d81`. Existing user changes were preserved.
- `graphify explain "relationship_service" --graph graphify-repository-wide\graphify-out\graph.json` and `graphify path "list_relations_for_knowledge_object" "list_relationships_for_node" --graph ...` both exited 0. Source inspection confirmed the endpoint passes `GraphNodeType.KNOWLEDGE_OBJECT`; the query filters endpoint type, UUID, and organization.
- GitHub `ChatGPT` branch reads confirmed both guide paths exist. Local `NEW_LAPTOP_SETUP.md` blob `0de365c9d0a2d7795fb6a59e4148bdc7d4993f0c` matches remote. Local `START_HERE_NEW_LAPTOP_FA.md` blob `3ad22266e8e125fa8205e09c2242459cadbfe6a0` differs from remote blob `a303c5e0afce78641d01615e92f9c33f4f8572b6` only at the trailing blank line; no guide content is missing from the PR.
- GitHub Actions associated with commit `690ace719f46f3e214f61ad15cbb3d81aefd352b`: Backend CI success; WordPress plugin CI success.
- The local relationship-scoping regression is uncommitted and is absent from the remote branch version of `test_relationships.py`. Its runtime test remains unverified: this environment could not access Docker, local port `55432` was unreachable, and its Python lacked pytest and backend dependencies.
- Router was attempted per project instructions but could not initialize Codex state/app-server access; its feedback parser also rejected a UTF-8 BOM. No route execution was confirmed.
- This session changed only `docs/ai-context/PROJECT_CURSOR.md`; no tests, migrations, commits, or pushes were run.

### Follow-up — typed relationship lookup


- Expanded the local same-UUID regression to put an entity with the knowledge object's UUID on both the subject and object sides, then add a real knowledge-object edge. The endpoint must return exactly the real edge, proving that type filtering does not hide valid relationships.
- Reviewed the relationship API, model, and service call sites. The knowledge endpoint is the only caller of `list_relationships_for_node`; it passes `GraphNodeType.KNOWLEDGE_OBJECT`. Clarified the service docstring.
- Python AST parsing of the three affected source/test files succeeded; `git diff --check` succeeded. The PostgreSQL regression has not been executed in this environment. No commit or push was performed.

### Graph evidence candidate pagination — 2026-11-29

- Owner reported `ALL PASSED` for the relationship evidence attachment browser workflow after the viewer button's hidden styling was corrected.
- Subsequent local changes paginate the candidate evidence picker, retain earlier options when a later request fails, retry that same page, filter already linked/selected evidence, and restore the picker after a successful attachment. Browser harness includes a later-page failure/retry. These new pagination changes have not yet been run on the owner's host.
- Preserve the disposable PostgreSQL rule when checking relationship API changes. No database changes were made for the candidate picker.
- Local `node --check visual-harness/e2e/knowledge-detail.js` and scoped `git diff --check` exited 0. Browser execution from the Codex sandbox exited 2 because Edge closed at launch (crashpad pipe ended); run the browser harness in the owner's interactive PowerShell session before claiming runtime PASS.

### Relationship evidence unlink — 2026-11-29

- Owner reported `ALL PASSED` for the candidate pagination browser harness in interactive PowerShell. This is owner-reported runtime evidence.
- Added an editor-only DELETE for a tenant-scoped relationship evidence link, with an audit record in the same transaction. Deleting a link preserves the original evidence row and its review status. Added regression assertions for cross-tenant denial, missing links, unlinking and reattaching.
- Knowledge detail offers a confirmed unlink action for editors. The browser harness covers cancellation, failed deletion and retry, successful list refresh, and viewer restrictions. New unlink behavior has not yet been run on the owner's host or against disposable PostgreSQL; request those focused checks before marking it verified.

### Global explorer evidence inspection — 2026-11-29

- Owner subsequently reported `ALL PASSED` for the focused relationship API and knowledge-detail browser suites: 12 API tests passed; browser harness passed. These are owner-reported runtime checks.
- Added lazy evidence inspection to the global organization relationship explorer, matching the per-knowledge view: edge direction, evidence summary, true review status, page number, and source navigation. No evidence requests occur until a user expands an edge and opens a finding. Added a focused mock assertion in `knowledge-list.js`.
- JavaScript syntax and scoped diff checks passed. The new global-explorer assertion has not yet run in a browser. Larger graph-spec requirements remain open: concept/path queries, typed registries and lifecycle, document-location granularity beyond existing evidence fields, graph visualization/progressive canvas exploration, automated ingestion/entity resolution, contradiction/gap workflows, saved views, and scale/performance evaluation. This change does not complete the full `گراف.txt` specification.

### Bounded knowledge path discovery — 2026-11-29

- Added authenticated `GET /api/v1/relationships/paths` for typed source/target nodes, maximum depth (1–5), and result count (1–20). It searches only within the caller's organization, rejects foreign or missing endpoints, and returns candidate paths with relationship status, confidence, and linked evidence/support/contradiction counts. The API labels traversal direction separately from the stored predicate endpoints; it does not assert causality.
- Search is bounded by maximum node degree (500), examined edges (5,000), depth, and number of paths. Over-limit search returns 422 rather than silently presenting a partial result.
- Added API regression coverage for mixed node types, linked evidence counts, depth limits, tenant isolation, and reverse traversal preserving the original predicate endpoints.
- Static Python compilation, schema import, route-registration check, and scoped `git diff --check` passed. Owner reported the isolated relationship suite as `14 passed in 20.17s` with `RELATIONSHIP TESTS PASSED`; this is owner-reported runtime evidence. A separate attempt from this sandbox could not start Docker because of `permission denied` for `npipe:////./pipe/dockerDesktopLinuxEngine`; no sandbox test container or database was started.
- Added a per-knowledge path explorer to the live knowledge detail screen: typed destination options come from that knowledge object's actual entities and recorded relationship endpoints; users choose max depth, inspect candidate paths, see stored relationship status and traversal direction separately, and open each step's evidence lazily. Empty/error/retry states, stale-screen handling, responsive layout, and Persian labels are included. Added focused browser assertions for the typed query, reverse traversal, provenance laziness, empty/error/retry, and Persian labels.
- JavaScript test files and all 21 inline scripts passed syntax parsing. Owner first found one destination-option assertion that assumed browser-specific `localeCompare` ordering; it was changed to compare option keys. Owner then reran `knowledge-detail.js` and reported `ALL PASSED`. Browser runtime verification from this sandbox remains unavailable: Edge closed during Playwright startup (`TransactNamedPipe: The pipe has been ended`).
- Added authenticated `GET /api/v1/relationships/nodes/search` for tenant-scoped, typed, paginated matching of Knowledge Objects and Entities (including entity aliases). Its regression test covers alias matching, type filtering, pagination, escaped wildcard input, whitespace rejection, and authentication. Static Python compilation and scoped diff checks passed; runtime API test is pending.
- Added a global graph path finder to the Knowledge relationship explorer. It searches source and destination nodes, calls the bounded path API, displays canonical names, typed nodes, stored predicate/status, traversal direction, and evidence counts, and lazily opens source-backed evidence for a selected path step. Persian labels and responsive layout are included. `knowledge-list.js` now mocks this flow and asserts tenant-typed node search, path query fields, reverse traversal, and evidence laziness. Syntax checks passed; the sandbox Edge launch failed with `TransactNamedPipe: The pipe has been ended`, so this new browser flow still needs owner-side E2E verification.
- Search ranking, richer canonical labels, concept/relationship registries and lifecycle, ingestion/entity resolution, contradiction/gap workflows, saved views, graph canvas/progressive expansion, AI Chat integration, and performance/security evaluation remain open. No overall graph-completion claim is made.

### Graph continuation checkpoint — 2026-11-29

- Added global typed node search and path discovery to Knowledge, and bounded direct-neighborhood API/UI with lazy loading. The neighborhood map is an SVG with status-patterned edges, typed labels, accessible descriptions/list fallback, and click/Enter/Space expansion for neighbor nodes.
- Fixed page accumulation in the SVG map: loading another neighborhood page now merges its unique typed nodes and relationships instead of replacing the previously visible map, while preserving the corresponding list. `knowledge-list.js` now includes a second-page failure/retry case, map accumulation assertion, and keyboard activation assertion. These new browser assertions have not been executed yet.
- Added authenticated `GET /api/v1/relationships/audit/summary`, returning tenant-scoped counts for relationship statuses, missing source references, evidence-linked/unlinked relationships, and support/contradiction/mixed/neutral evidence links. These are raw inventory counts, not confidence or scientific-quality scores. The dashboard loads this summary lazily when its graph explorer opens, localizes the labels/counts, and shows an em dash for a missing field rather than treating unknown as zero. Added API tenant-isolation/count assertions and browser assertions for lazy loading, honest labels, and Persian digits. Neither test suite has been run yet.
- Added role-gated relationship lifecycle controls to both the organization graph and each knowledge-tree graph. Authorized owners/admins/researchers/editors can change recorded/disputed/superseded status via the existing audited tenant-scoped PATCH endpoint; the UI preserves the evidence review state, does not save until an explicit click, and retains the old state on failure. Added a global-graph E2E mock/assertion for status save. Runtime checks remain pending.
- The owner reported a timeout in `knowledge-list.js` while filling the first global path search field after the global graph evidence/locale interactions. The harness now checks graph expansion and both visible fields before filling, recovers by reopening the graph if it was closed, and emits an immediate diagnostic instead of waiting 30 seconds if the fields are still absent. This updated harness has not been rerun; if it fails, capture the new `global graph keeps both path fields visible...` values to identify whether the screen, toggle, results panel, or fields disappeared.
  - Follow-up from the owner confirmed the first field locator still timed out in the older run. Recovery now also reopens the panel if either fieldset/input is missing, and waits explicitly for both inputs before filling. The failure remains unverified until the updated `knowledge-list.js` is run in the interactive Edge host.
  - The next run exposed a second harness issue: the test changed its mocked user from viewer to owner after connecting, while the dashboard intentionally caches the role for one connection. The global graph editor therefore remained hidden. The mock now starts as owner before `AIOL_LIVE_CONNECT`; the separate detail E2E still checks viewer restrictions. Static syntax/whitespace checks pass; browser runtime is pending.
  - After correcting the cached-role setup, the owner reported a timeout waiting for path inputs inside two visible `.kd-path-field` elements; the diagnostic showed both fieldsets had zero inputs. Root cause: locale refresh updates an i18n-marked `<label>` through `textContent`, deleting its nested input. Global node-search and path-depth labels now put only the translatable text in a child `<span>`, preserving their input/select controls. The E2E checks now verify both inputs and the depth selector survive the EN→FA→EN round-trip. Static checks pass; rerun the browser harness in the user's interactive Edge host to confirm at runtime.
  - After the locale fix, the user reported the next Playwright timeout on a generic `.locator('button')` in a path field. Each field also contains a hidden retry button from `messageBox`, so that selector targeted a non-visible control. The test now clicks the direct `Search nodes` button and the pager's `More matches` button by scoped selectors. Runtime confirmation remains pending.
  - The owner then reached the merged neighborhood SVG click and reported that no `.kd-neighborhood-node[role="button"]` was found after page two. The harness now checks every SVG node's root marker, role, tabindex, accessible name, and text before clicking, and fails immediately with the rendered node state if there is no actionable neighbor. The UI draw routine already sets `role=button` and keyboard/click handlers on every non-root node; this runtime discrepancy is pending diagnosis from the new assertion output.
  - The owner next reported a timeout on the SVG group click. Because the prior node-state assertion did not abort, at least one interactive role is present; the test now targets the visible SVG circle within that role-marked group. Click events bubble to the group's production handler, while the later Enter-key assertion continues to verify keyboard operation. Runtime confirmation remains pending.
  - Latest owner-host run completed the full `knowledge-list.js` flow and passed the locale-preserved search inputs, graph node search, neighborhood pagination, SVG click/keyboard navigation, path search, and evidence loading. Two assertions failed only because expected strings differed from actual output: the API mock records an absolute URL, and SVG aria labels retain FSI/PDI marks around Latin names. Expectations now match those actual values. Rerun `knowledge-list.js` to confirm the two corrected assertions.
- Static checks run in this session: `node --check visual-harness/e2e/knowledge-list.js`; Python `compile()` parsing for the graph API/service/schema/test files; `node --check` for the extracted inline `knowledgeList` script; and `git -c core.whitespace=cr-at-eol diff --check` on the affected graph files. All completed successfully. No browser, database, integration, or full test suite was run, per the owner's instruction to leave tests until the final stage.
- The repository's `agent-auto-router/scripts/aar.ps1` entrypoint was not present at that path; no routed model execution is claimed.
- Current graph sequence: (1) evidence links; (2) typed node search; (3) bounded paths; (4) per-tree path UI; (5) global path UI; (6) bounded neighborhoods; (7) progressive SVG exploration; (8) tenant-scoped audit summary API; (9) dashboard inventory view; (10) role-gated relationship lifecycle management and final acceptance. Runtime acceptance remains open until API and browser suites pass on a host with Docker and Edge available.
  - Stage (10) was attempted on 2026-11-29 but is **blocked, not passed** in this execution host. Latest attempt of `node .\visual-harness\e2e\knowledge-list.js` exited 2 before any assertions because Edge headless closed at launch (`TransactNamedPipe: The pipe has been ended`) while Playwright requested a sandbox-managed temporary user-data directory. The harness fix for the cached role has not yet been exercised. `& .\scripts\test-relationship-isolated.ps1` also failed before starting PostgreSQL because the Docker Desktop engine pipe `npipe:////./pipe/dockerDesktopLinuxEngine` was unavailable. No database container started and no API tests ran. Run both commands from the owner's interactive PowerShell host with Edge and Docker Desktop available; retain each exit code and full summary. If either fails, fix the specific failure and repeat before closing stage 10.
- Larger master-spec requirements remain open after this sequence: controlled predicate registries and lifecycle, ingestion/entity resolution and merge review, source-location granularity, durable graph audit/version history, saved views, contradiction/gap workflows, AI chat integration, and scale/security measurements. Do not claim the full graph specification is complete just because this 10-step implementation slice passes.

### Latest graph browser acceptance — 2026-11-29

- The owner reports that the latest `visual-harness/e2e/knowledge-list.js` and `visual-harness/e2e/knowledge-detail.js` runs both ended with `ALL PASSED`. This verifies the current graph UI paths covered by those harnesses, including typed search, path discovery, neighborhood expansion, evidence inspection, role limits, and Persian localization.
- The owner previously reported `14 passed in 20.17s` and `RELATIONSHIP TESTS PASSED` for the isolated relationship API suite. I could not perform a redundant rerun in this execution because Docker Desktop's `desktop-linux` named pipe returned `permission denied` at `docker info`, before any container was created. No database or container was changed; the 14-test result remains owner-reported runtime evidence.
- Together, the owner-reported 14 passing API tests and the latest `knowledge-list.js` and `knowledge-detail.js` browser runs indicate that this 10-step implementation slice is green. A fresh API rerun could not be performed in this execution because Docker named-pipe access was denied; rerun `& '.\scripts\test-relationship-isolated.ps1'` from the repository root only if relationship backend code changed after the 14-test run or before merge. The script uses a uniquely named temporary pgvector container and tmpfs data, then stops only the container it started.
- The wider graph specification still has open work: controlled predicate registry, source ingestion/entity resolution, precise document locations, durable graph version/audit history, saved views, contradiction/gap workflows, chat integration, and scale/security measurements.
### Graph roadmap — Step 1: governed relationship predicates — 2026-11-29

- Added a versioned registry (`1.0.0`) for 31 predicates currently representable by AIOL's `entity` and `knowledge_object` graph nodes. Each entry carries its label, semantics, allowed endpoint pairs, directionality, causal flag, evidence requirement, inference policy, display style, validation rules, and write availability.
- Added authenticated `GET /api/v1/relationships/predicates`. `RelationshipCreate` and the service now reject unknown predicates, unsupported endpoint pairs, and disallowed self-links. Causal predicates are visible in the registry but cannot be written until verified supporting evidence and human review are implemented. The database varchar and old reads are preserved; no migration or data rewrite was needed.
- Recorded the decision in ADR-141. Unsupported relationship families that need Claim, Study, Evidence, Source, or other graph node types remain deferred until those node types are modeled.
- Verification completed here: Python AST parsing of five changed Python files passed; all 31 registry entries were unique; direct registry checks, Pydantic request-schema checks (one allowed case and four rejected cases), and registry response-schema validation passed; tracked-file whitespace check passed.
- The isolated PostgreSQL integration script was attempted but stopped before creating a container because this execution environment denied access to Docker's `desktop-linux` named pipe. No database or container changed, and the integration tests did not start. Runtime acceptance for Step 1 is still pending the owner's host run of `& '.\scripts\test-relationship-isolated.ps1'` from the repository root.
- Do not start Step 2 until that focused integration run passes. Keep the broader graph backlog below open.

#### Step 1 test correction — 2026-11-29

- The owner ran the isolated integration suite: 15 tests passed before `test_graph_node_search_is_tenant_scoped_typed_and_paged` failed. The failed assertion expected no Entity named `Taranjabin`, although `_setup_two_entities` creates exactly that Entity alongside the same-named Knowledge Object. The typed search correctly returned the matching Entity.
- Corrected the test to assert one Entity result with the expected entity ID; the service/API filter was not changed. Test-file AST parsing and scoped whitespace checks passed.
- A fresh run from this execution still cannot reach Docker (`permission denied` on `npipe:////./pipe/dockerDesktopLinuxEngine`) and stopped before creating a container. The full isolated test suite must be rerun on the owner's interactive host before Step 1 is closed.
#### Step 1 search-test follow-up — 2026-11-29

- The owner reran the isolated suite after the first test correction. Fifteen tests passed; the typed Entity search then returned two substring matches, so a fixed count of one was still too strict. The implementation intentionally searches canonical names and aliases by substring.
- Reworked the assertion to verify the actual contract: total equals returned IDs for this small fixture, every result is an Entity, and the known `Taranjabin` Entity is present. This avoids assuming that the search phrase is unique while still verifying type filtering.
- Python AST and scoped whitespace checks passed. Runtime verification after this second correction is pending; this execution host still cannot access Docker Desktop's named pipe, so it cannot rerun the isolated PostgreSQL suite.
#### Step 1 pagination assertion correction — 2026-11-29

- The latest owner run reported `assert 2 == 1` after 15 tests passed. This was the test equating `Page.total` (all matches) with the number of rows in the returned page. Updated it to the correct pagination invariant `total >= page_length`, while retaining checks that every returned node is an Entity and the known `Taranjabin` Entity is present.
- The API implementation and query were not changed. Python AST parsing and scoped whitespace checks passed. The isolated database suite still needs one full rerun on the owner's host; this execution host cannot access Docker.

#### Step 1 tenant-search assertion follow-up — 2026-11-29

- The owner reported another `assert 2 == 1` in the same search test, with 15 tests passing before it. The fixture creates both the owner Entity `Mannitol` and `Mannitol derivative`, so the untyped substring search `q=Mannitol` correctly returns two rows.
- Updated the owner-search assertion to check both expected entity IDs; the tenant-isolation assertion continues to require only the other tenant's Knowledge Object. No search-service behavior was changed.
- Python AST parsing and `git diff --check` passed. A full isolated-suite rerun is pending to confirm the exact failing assertion is cleared; do not advance to Step 2 until it passes.

#### Step 1 runtime gate and Graph roadmap Step 2 — 2026-11-29

- The owner reported `20 passed in 27.39s` followed by `RELATIONSHIP TESTS PASSED` for the isolated relationship suite. This closes the Step 1 runtime gate on owner-reported evidence; this session did not rerun the suite.
- Implemented the next domain slice for relationship provenance/review lifecycle: controlled relationship origin, a separate validation status, append-only review events, a paged tenant-scoped review history API, and a review transition API. Manual API-created relationships start as `user_asserted` plus `evidence_review_required`; the existing active/disputed/deprecated status remains independent.
- `validated` now requires a linked, human-reviewed `verified` Evidence row marked as supporting. Evidence-link edits and Evidence content/review changes reopen validated relationships and preserve the transition history. The causal predicate write gate is unchanged.
- Files changed in this slice: `cloud-core/app/models/enums.py`, `cloud-core/app/models/relationship.py`, new `cloud-core/app/models/relationship_review_event.py`, `cloud-core/app/models/__init__.py`, `cloud-core/app/schemas/relationship.py`, `cloud-core/app/services/relationship_service.py`, `cloud-core/app/services/evidence_service.py`, `cloud-core/app/api/v1/relationships.py`, new migration `cloud-core/migrations/versions/0071_relationship_review_lifecycle.py`, and this decision/cursor documentation.
- Runtime/database tests were not run in this session. The new migration and API are therefore `IMPLEMENTED_BUT_UNVERIFIED`; execute `& '.\scripts\test-relationship-isolated.ps1'` from the owner's interactive PowerShell host before treating this slice as accepted. Do not use `aiol_postgres`.
- Remaining gaps after this slice: display and manage validation status/history in the graph UI; add regression coverage for allowed/denied transitions, verified-evidence gating, tenant scope, and automatic reopening; integrate non-user origins with ingestion; protect against direct SQL mutation; continue the master-spec stages for source locations, entity resolution, graph version history, contradiction/gap workflows, Chat integration, and performance/security measurement.

#### Step 2 graph UI continuation — 2026-11-29

- Connected relationship origin and validation lifecycle to the global graph list, per-knowledge graph, neighborhood results, and path steps in `visual-harness/index.html`. Missing fields are labeled as unreported rather than inferred.
- Review history loads only when opened and pages through the tenant-scoped review API. Authorized roles can submit only backend-defined lifecycle transitions exposed by the UI, with a required review note; the server remains authoritative. Existing active/disputed/deprecated status controls remain separate.
- Added Persian strings and compact responsive styles for lifecycle metadata, history, and the review form.
- Static JavaScript syntax check of the containing inline application script passed with `node --check` (exit 0). The unscoped `git diff --check` reports CR-at-EOL whitespace across the overall dirty tree; scoped `git -c core.whitespace=cr-at-eol diff --check -- visual-harness/index.html docs/ai-context/PROJECT_CURSOR.md` passed (exit 0).
- At the end of this UI-only pass, API/browser suites were still unrun. The follow-up below adds focused assertions, but execution stopped before either suite could start. The shared graph coordinator script is absent at the configured path, so its `mark` command could not be run.

#### Step 2 focused coverage and ingestion boundary — 2026-11-29

- Added relationship API regressions for manual-origin defaults, the verified/human-reviewed supporting-evidence gate, required review notes, viewer/editor roles, tenant-scoped paged history, and automatic reopening after evidence-content or evidence-link changes.
- Extended `visual-harness/e2e/knowledge-detail.js` to cover origin/review display, lazy empty history, required notes, failed-save preservation, successful transition/history refresh, separation from active/disputed/deprecated status, and viewer read-only access.
- Static checks passed: `node --check` for the inline application script and browser harness; AST parsing of `cloud-core/tests/test_relationships.py` using the dedicated `D:\AIOL-Test\relationship-venv\Scripts\python.exe`; scoped `git -c core.whitespace=cr-at-eol diff --check` on the changed files.
- Runtime blockers: `scripts/test-relationship-isolated.ps1` exited 1 before starting a container because Docker access to `npipe:////./pipe/dockerDesktopLinuxEngine` was denied; no database/container was changed. `node .\visual-harness\e2e\knowledge-detail.js` exited 1 before browser launch because `playwright-core` is absent and `PLAYWRIGHT_CORE` is unset. The added API/browser assertions are therefore unverified. `py -3.13` is unavailable in this execution; the dedicated D: Python was used for AST parsing.
- **FACT:** a bounded scan of `cloud-core/app` found the only `Relationship(...)` constructor in `relationship_service.py` and its only creation call in the manual `/relationships` API. `ingestion_service.py` processes document extraction but does not create graph relationships. `claim_service.create_claim` is independent and has no graph path to `create_relationship`; Claim and Relationship currently have no lineage link.
- **INFERENCE:** deriving graph edges from Claims without a Claim-to-Relationship provenance link and deduplication/reconciliation rules could lose lineage or create duplicate assertions. No non-user origin was wired to an ingestion producer in this slice.
- **UNKNOWN / next exact action:** choose the ingestion contract: (1) derive graph edges from structured Claims with explicit Claim lineage and duplicate reconciliation, or (2) build a separate source-to-graph extraction pipeline with source-location provenance. Do not assign `extracted`/`inferred` origins until a trusted producer and lineage rule exist. After that contract is set, rerun the isolated API suite and focused browser harness when Docker and Playwright are available.

#### Step 3 — Structured Claim to graph projection — 2026-11-29

- Added migration 0072 with a nullable, unique `relationships.source_claim_id` foreign key and migration 0073 with persisted `claims.relationship_origin`. Existing user-authored Claims are backfilled as `user_asserted`; legacy `source_generated=true` Claims keep unknown origin as NULL rather than receiving a guessed value.
- Claim service create/update/review now synchronizes a one-to-one graph projection only for Entity-to-Entity Claims whose predicate is registered and endpoint-compatible. Literal or incompatible Claims remain Claims without an edge. Draft/pending Claims start as `candidate`; approval advances a non-duplicate edge to evidence review. Duplicate edges remain separate and the new projection starts at `reconciliation_required`.
- Public Claim requests cannot set generation/origin metadata. Trusted internal service callers can set `source_generated` only with an explicit origin. The current document-ingestion workflow still has no structured Claim extraction producer.
- Relationship responses, filtered relationship listing, path steps, and graph review display expose `source_claim_id`. ClaimEvidence remains the evidence source of truth; a projection can validate only after its Claim is approved/human-reviewed and verified supporting evidence exists. Path counts and graph audit summary roll up ClaimEvidence without double-counting evidence already directly linked to the same relationship. Claim, ClaimEvidence, and Evidence changes reopen validated edges with review history.
- Added Claim API regressions for public provenance spoofing, entity projection, literal omission, duplicate reconciliation, projection retirement/reactivation, Claim approval gate, ClaimEvidence validation/reopening, and path/audit evidence counts. Browser fixture now asserts source Claim lineage. The isolated test runner accepts a focused list of test files.
- Static verification: 11 Python files parsed; service/model imports and PostgreSQL rollup SQL compilation passed; pytest collected 50 focused tests; Alembic history recognized 0072→0073; inline application script syntax (21 blocks), browser harness syntax, and Persian i18n coverage passed (0 untranslated templates); scoped whitespace check passed.
- Runtime API tests did not start: the isolated runner stopped before container creation because Docker denied access to `npipe:////./pipe/dockerDesktopLinuxEngine`. The `aiol_postgres` database was not used and no database/container was changed. Browser E2E remains unrun because `playwright-core` and `PLAYWRIGHT_CORE` are unavailable. The configured graph coordinator files are absent, so the required checkout `mark` could not be run; no graph was rebuilt or edited.
- **FACT:** the current document ingestion service does not create structured Claims; only existing Claim service writes can currently produce user-asserted graph projections. **UNKNOWN:** runtime migration/API/browser behavior remains unverified until Docker and Playwright are available.

#### Step 4 — Explicit document-to-KTP Claim extraction — 2026-11-29

- Added an editor-triggered `POST /api/v1/knowledge-transfer/documents/{document_id}/extract-claims` producer. It creates bounded, idempotent AIJob items under the caller's selected routing policy and uses the existing `ktp_v1` validator/reconciler. It reads the current DocumentElement conversion where available, otherwise the stored document text. Upload/conversion does not run model extraction automatically.
- KTP-created Claims now carry the trusted `extracted` relationship origin and create a one-to-one graph candidate when the Entity-to-Entity predicate is registered and compatible. Claims/Evidence remain draft and unreviewed. KTP ClaimEvidence changes reopen validated graph projections and recompute the evidence aggregate.
- KTP evidence with a DocumentElement must now quote text from that exact element; a supplied page must match the element's page. Evidence deduplication includes element/page location so identical quotes at distinct locations retain their provenance.
- Added three regressions for document-job idempotency and provenance, extracted-Claim graph projection, and wrong-element citation rejection. Static checks: Python AST parsing (4 files) and application imports passed; pytest collection found 10 tests. The focused isolated PostgreSQL run stopped before container creation because Docker access to `npipe:////./pipe/dockerDesktopLinuxEngine` was denied; no database/container changed. The graph coordinator scripts are absent, so checkout `mark` could not run; the shared Graphify graph was not modified.
- **FACT:** the extractor delegates AI calls, budgets, model routing, leases, and KTP reconciliation to existing services. It never approves extracted knowledge. **UNKNOWN:** runtime behavior remains unverified until the isolated PostgreSQL suite can run on the owner host; browser E2E was not run for this API-only change.

#### Step 5 — Entity label normalization and review-only resolution suggestions — 2026-11-30

- Entity create/update now stores canonical names and aliases in Unicode NFC with collapsed whitespace. Alias comparison uses case-folded normalized text to remove blanks, duplicate aliases, and aliases equivalent to the canonical name. Existing rows are not backfilled.
- KTP validation now adds up to five ranked near-name suggestions for unknown subject/object Entities, using normalized surface-form similarity at a 0.86 threshold. Candidates are scoped to the same organization and Knowledge Object. The unknown name stays rejected and remains in `entity_candidates`; suggestions are informational only and never create or merge Entities or graph records.
- Added regressions for create/update normalization, alias deduplication, near-name suggestions for both claim endpoints, same-Knowledge-Object scoping, and absence of Claim/Relationship writes. Static checks passed: AST parsing for four Python files, score sanity check, pytest collection of 18 focused tests, and scoped `git diff --check`.
- Runtime tests were attempted with `scripts/test-relationship-isolated.ps1` for `test_entities.py` and `test_v5_knowledge_reconstruction.py`; the runner exited 1 before creating its disposable container because Docker access to `npipe:////./pipe/dockerDesktopLinuxEngine` was denied. No database or container changed, and `aiol_postgres` was not used. The shared graph was not written; the configured coordinator `mark` script is absent.
- **FACT:** candidate lookup is tenant- and topic-scoped in `_entities`; the existing KTP validation response persists suggestions under `validation.claims[*].entity_resolution_suggestions`. **INFERENCE:** this can reduce manual typo handling, but the score does not establish identity and is not validated as a scientific or multilingual equivalence measure. **UNKNOWN / next exact action:** build the human accept/reject and merge-preview workflow with explicit alias/evidence/provenance preservation; only after review should a separate action mutate canonical graph state. Runtime behavior remains unverified until the disposable PostgreSQL suite can run.

#### Step 6 — Persist human decisions on Entity-match suggestions — 2026-11-30

- Added migration 0074 and tenant/topic-scoped decision and review-event tables. Current decision state is separate from immutable KTP validation; each decision change appends a review event and a tenant audit-log entry. Suggestion snapshot, KTP package, claim local ID, endpoint role, candidate Entity, reviewer, and required note remain queryable.
- Added editor-only `POST /api/v1/knowledge-transfer/packages/{package_id}/entity-resolution-decisions`, plus tenant-scoped paged reads for current decisions and review history. A candidate must be present in the persisted suggestion list for that package/claim/role. Composite foreign keys enforce that the package and candidate Entity share both organization and Knowledge Object.
- `confirmed_match` records a human judgment only. It does not add an alias, reprocess KTP, create a Claim, or change graph state. Added tests for confirmation→rejection history, audit logging, unoffered candidates, cross-tenant 404, viewer denial, and no automatic mutation.
- Static verification passed: AST parsing for nine Python files; imports of app models, review service and KTP API; model metadata registration and PostgreSQL DDL compilation; Alembic history recognizes 0074 as head; 21 focused tests collected; scoped whitespace check passed.
- The focused isolated PostgreSQL runner exited 1 before container creation because Docker access to `npipe:////./pipe/dockerDesktopLinuxEngine` was denied. No database or container changed; `aiol_postgres` was not used. The graph coordinator `mark` scripts remain absent, and the shared Graphify graph was not changed.
- **FACT:** decisions and review events are persisted independently of KTP/graph data; SQL and API scopes constrain candidate selection. **UNKNOWN / next exact action:** add an explicit, separately confirmed action that applies a `confirmed_match` to a KTP retry, then design a preview-first workflow for merging two existing Entity records while preserving Claims, relationships, evidence, aliases, and history. Runtime migrations/API behavior remain unverified until the disposable database is available.

#### Step 7 — Apply reviewed Entity matches, merge safely, and retain source locations — 2026-11-30

- Added a separately invoked application action for confirmed Entity-match decisions. It creates an immutable KTP child retry linked through `reprocessed_from_id`, applies only decisions that remain confirmed for that package, preserves the original raw package/validation, and is idempotent for the same reviewed state.
- Added preview-first Entity merge with tenant/topic checks, impact counts, blocking identity conflicts, and a token bound to current Entity data and impact. Approved execution records snapshots and append-only merge history, retargets Claims, projected Relationships and QueryGroups, retains ClaimEvidence/relationship identity and history, combines non-conflicting aliases and external identifiers, and leaves the source as a soft redirect. Immutable Intent IDs stay unchanged; reads also return `resolved_entity_id`.
- Improved KTP Evidence source-location snapshots with source/document/element identifiers, source URL/title, page, bbox, section path, table/cell position, block/parent/reading order, extraction provider/version, and original-text quote offsets. Normalization is mapped back to source-text offsets; unavailable location fields are not fabricated.
- A merged Entity GET responds using the repository's standard error envelope with `reason=entity_merged` and `merged_into_entity_id`. The owner-host regression run reported 8 passing tests before the merge assertion failed because it expected FastAPI's legacy `detail` property. Updated the assertion and structured error mapping; this correction still needs the owner-host rerun.
- Static verification after the correction: AST parsing passed for the error handler, Entity service, and Entity tests; 48 focused Entity/KTP/Relationship tests collected; scoped `git diff --check` passed; an in-memory API check confirmed the structured 409 envelope. The isolated PostgreSQL runner from this execution could not access Docker Desktop's named pipe and stopped before container creation. The owner's disposable database/container was not touched by this execution; `aiol_postgres` was not used.
- The owner reran `scripts/test-relationship-isolated.ps1` on the isolated disposable database with `test_entities.py`, `test_v5_knowledge_reconstruction.py`, and `test_relationships.py`: **48 passed in 67.67s; `RELATIONSHIP TESTS PASSED`**. This closes runtime verification for Step 7 on owner-reported evidence. The executor did not rerun the suite because its Docker named-pipe access is denied; no database/container was changed here.
- **Remaining:** alias provenance is not independently modeled; broader graph work remains open, including graph version/history, conflict and knowledge-gap workflows, and UI/browser acceptance where still missing. Do not claim the graph backlog is complete.

#### Step 8 — Graph versioning, alias provenance, and conflict-gap lifecycle — 2026-11-30

- Added migration `0077_graph_history_alias_provenance_conflict_gaps.py`: append-only Knowledge Object graph revision batches, alias event provenance, same-tenant/topic conflict-to-gap FK, and backfill of existing aliases as `legacy_observed` with unknown authorship/time.
- Added graph revisions for Entity create/update/merge, Claim create/update/review, ClaimEvidence/RelationshipEvidence changes, Relationship create/update/review, linked Evidence content/review, conflict detection/review, and KnowledgeGap create/update. Added tenant-scoped `GET /knowledge/{id}/graph-versions`, interval comparison, `GET /entities/{id}/alias-history`, and direct tenant-scoped conflict reads for linked-gap review.
- Conflict detection now requires verified and human-reviewed evidence; aggregate recomputation invokes it within the same transaction. Each conflict synchronizes one shared actionable conflict gap. Gap status and recommended action are driven by conflict review; direct editor attempts to desynchronize those fields return 409.
- Added a lazy Graph History panel with paging and comparison to the Knowledge detail UI, plus Persian translations. Knowledge-gap detail now opens its exact linked conflict, displays both reviewed findings, and supports reasoned status review from the same page. Added API regressions for alias editor/merge attribution, conflict-to-gap creation/idempotency/lifecycle and tenant-scoped reads, graph revision content/status transitions, and tenant scope; expanded the gap browser regression for linked-conflict review.
- Static/runtime preparation passed: Python compileall; app import and mapper configuration; OpenAPI generation; PostgreSQL DDL compilation for 140 tables; Alembic offline render for 0076→0077; 87 focused tests collected; browser harness `node --check`; Persian coverage complete for `screen-knowledge-detail`.
- Runtime limits: the actual isolated test runner could not be started here because Docker Desktop denied named-pipe access (`npipe:////./pipe/dockerDesktopLinuxEngine`). The browser E2E script could not start because `playwright-core` is missing. No Docker container or database was created or changed; `aiol_postgres` was not used. A full Alembic offline render also stops at older migration 0017's intentional PostgreSQL-version guard; the targeted 0076→0077 render passed. The 48-pass owner report from Step 7 is prior evidence, not a runtime result for this step.
- **Current state:** the listed graph implementation gaps have code paths, APIs, migrations, and focused regression coverage. The next gate is to run the focused isolated suite and `visual-harness/e2e/knowledge-detail.js` plus `visual-harness/e2e/gap.js` on the owner's Docker/Playwright host, fix any failures, and then rerun all three. Do not mark Step 8 runtime-verified until those results are returned.

#### Step 8 verification follow-up — 2026-11-30

- The owner reported `51 passed in 68.17s` and `RELATIONSHIP TESTS PASSED` from the disposable relationship test runner. The exact `-TestFiles` selection was not included in that report, so this confirms the executed 51 tests, not all 87 previously collected focused tests.
- The owner ran `visual-harness/e2e/knowledge-detail.js` with Playwright/Chromium and reported `ALL PASSED`. The browser test exposed a regex assertion error and a review retry that lost the chosen validation status after a failed save; both were corrected.
- The owner then ran `visual-harness/e2e/gap.js` and reported `ALL PASSED`. That test exposed an undefined local template helper and a review API call passing method/body as positional arguments, which sent GET instead of POST; both were corrected. The browser test now covers the linked conflict findings, review request, and synchronized gap status.
- Static checks after the fixes passed: compilation of all 21 inline scripts, `node --check` on the browser harness, Persian template coverage with zero missing entries, and scoped `git diff --check` with CR-at-EOL handling. Runtime pass results are owner-reported; this executor could not launch Chromium or access Docker Desktop. No commit, push, graph regeneration, or database change was performed by this executor.
- **Next:** confirm the full intended Step 8 API test selection, then continue the next graph acceptance slice. Do not equate the 51-test subset with the 87 collected tests without that confirmation.

#### Step 8 expanded verification preparation — 2026-11-30

- The four focused files `test_knowledge_graph_versions.py`, `test_relationships.py`, `test_entities.py`, and `test_v5_knowledge_reconstruction.py` currently contain 2+22+10+17 = 51 top-level tests, matching the owner's pass count. This identifies a plausible file selection, but the original command was not supplied.
- Adding `test_claims.py`, `test_claim_evidence.py`, `test_evidence.py`, `test_evidence_verification_invariant.py`, and `test_knowledge_gaps.py` yields 103 collected tests across nine files (`pytest --collect-only`, exit 0). The earlier 87 count reflects a narrower/earlier selection and must not be used as the current expanded-suite total.
- Attempting those nine files through `scripts/test-relationship-isolated.ps1` exited 1 before test execution: Docker Desktop named-pipe access was denied during throwaway container creation. No database or container was changed. Run the nine-file suite on the owner's interactive host and resolve any failures before marking expanded API coverage complete.
- The owner ran the expanded nine-file disposable-database suite on the interactive host and reported **103 passed in 126.97s; `RELATIONSHIP TESTS PASSED`**. Together with owner-reported `ALL PASSED` for `knowledge-detail.js` and `gap.js`, this closes the focused Step 8 API/browser gate for the tested scope. The older 87-test collection count is superseded by this current 103-test run.
- Clarification of roadmap names: the earlier ten-stage implementation slice (SVG exploration at stage 7; audit summary at stage 8) was already reported green. The owner's separate seven-item **full graph specification** has items 1–5 implemented in slices above; its remaining items are (6) persistent saved graph views and evidence-grounded chat integration, and (7) scale, concurrency and tenant-isolation measurement. Do not label these full-spec items completed from the 103-test result.

#### Full graph specification item 6 — saved node-search views, first slice — 2026-11-30

- Added migration 0078, `GraphSavedView`, and authenticated create/list/live-run/delete endpoints at `/relationships/views`. Views store only bounded node-search parameters; results are resolved at request time within the user's organization. Reads and deletes require the original creator's user ID as well as organization ID; no cross-user sharing or stale node snapshots are implied.
- Added a regression for live results, private list/read/delete, cross-tenant 404, whitespace validation, and deletion. Model import, PostgreSQL DDL compilation, route registration and 23 relationship tests collected successfully. The isolated runtime runner exited 1 before tests because this executor cannot access Docker Desktop's named pipe; owner-host rerun is required. The earlier 103-pass result predates this new code.
- This is a partial item 6 implementation. Saved graph filters beyond typed node search, subgraph snapshots, UI, evidence-grounded chat consumption, and item 7 performance/concurrency measurement remain open. No chat retrieval behavior was changed.

#### Full graph specification items 6 and 7 — saved views, chat, and scale — 2026-11-30

- The owner reported **23 passed in 33.12s** for the relationship suite with migration 0078 and the saved-view API.
- The Knowledge explorer now lets users save a typed search, reopen its live results, explore their neighborhoods, and delete the view. The website chat exposes the user's views as an optional scope per question. Both JSON and SSE chat endpoints accept that scope and enforce ownership and allowed topics before retrieval. The chat cites verified ClaimEvidence from recorded graph projections, keeps the normal citation validation, and reports when its bounded selection was truncated. A view with no eligible evidence returns the existing unknown state without starting research.
- Added browser coverage for save/open/delete and a chat regression for projected citations, a foreign view, and an empty view. The three Playwright scripts `knowledge-list.js`, `knowledge-detail.js`, and `gap.js` each exited 0 with `ALL PASSED` using Chromium Headless Shell. Changed Python and JavaScript syntax checks also passed. The focused relationship/chat/privacy suite collected 91 tests with exit 0. Its database run needs the owner host.
- `scripts/test-relationship-isolated.ps1 -GraphScale` provisions a uniquely named disposable PostgreSQL database and drives the real FastAPI app through in-process ASGI. It tests 2,000 and 20,000 entities across two organizations and concurrency levels 1, 8, and 24. It reports p50/p95/max latency and throughput for search, saved views, neighborhoods, paths, audit and evidence. It checks tenant isolation, owner-only views, viewer permissions, and bounded dense-node traversal.
- **Item 7 runtime result:** the owner reported `GRAPH SCALE AND ISOLATION PASSED`. The supplied large-graph evidence row at concurrency 24 over 72 samples measured p50 261.4 ms, p95 447.1 ms, maximum 483.4 ms, and 83.6 requests/s. The other timing rows were not supplied. This executor's database attempt stopped before provisioning with Docker named-pipe access denied.
- **Item 6 owner result:** the owner reported `ALL PASSED` for the item 6 test. The supplied line does not identify the test command or count. The laptop queue retains the 91-test database selection for the final mobile branch revision.

#### F-1 privacy, explicit sharing, and support consent — local continuation, 2026-12-02

- **Workspace boundary:** work is in `AIOL-review/working`, compared with the supplied baseline `AIOL-review/repo`. This is a partial review snapshot without `.git`; no branch status, commit, push, deployment, or live repository update is available from this workspace.
- Added owner-scoped fields and fail-closed migrations `0079_user_library_ownership.py` and `0081_graph_relationship_ownership.py`; added per-user online-search preference migration `0080_user_online_search_consent.py`. Current migration chain continues through `0082_knowledge_object_shares.py` and `0083_support_access_grants.py`. No migration was applied in this session.
- Added explicit, revocable, same-workspace knowledge-object shares (`KnowledgeObjectShare`, service, API routes, and account Settings UI). A share grants answer retrieval in the recipient's chat; it does not grant dashboard CRUD or raw-file access. Chat revalidates the active grant and the topic's current owner. Retrieval filters source evidence to that owner and now drops a chat Claim when no owner-visible evidence remains.
- Added short-lived user consent (1–4 hours, default 2, revocable) for platform-admin support. The user Settings UI explains the exact scopes. `/admin/users` always masks name/email; `/admin/support/consents` lists only active consenting users and audits each profile-list read; profile and aggregate-structure reads recheck active consent and are audited. Structure output is counts only and explicitly states `content_returned: false`. No admin support endpoint returns source text, uploaded files, evidence details, chats, or generated knowledge.
- Restricted Evidence APIs and provenance lookup to the source owner. Document-element lookup first resolves an owner-visible document, avoiding a same-tenant foreign-element existence check before ownership.
- Added the consent-only support panel to the platform Users screen. It does not load consented profiles in the background: an admin must explicitly refresh the active-consent list and choose a user. Rendering uses `textContent`/DOM nodes. The panel calls the new admin endpoints and shows only profile metadata and aggregate counts.
- Dashboard source used for the local frontend extension: `website/dashboard/index.html` from GitHub ref `handoff/mobile-2026-12-01`, original blob `97f7d5030059f5cc3cadf8ccf6501a430b72b8a0`. The branch page is a large prototype with representative fixture screens and a manual Cloud Core URL/token connector; connecting the new panel to the real endpoint is code-level integration, not deployment or runtime proof.
- **Static checks only:** Python AST parse — 60 files, zero syntax errors; Node syntax parse — six app JS modules; inline JS parse — 4 scripts in `website/chat.html` and 21 in `website/dashboard/index.html`, zero syntax errors; migration metadata confirms 0079→0080→0081→0082→0083. Call-site review confirms all local `get_evidence_or_404` calls pass the actor user ID. No tests, app server, browser, migration, or database were run.
- **Blockers/unknowns:** the complete checkout, Git metadata, PowerShell (`pwsh`), Graphify artifacts, and the dashboard's build/deploy/runtime configuration are absent from this snapshot. The user-data folder-per-account suggestion is not implemented here; current isolation is row ownership plus tenant filters. Online research remains subject to workspace admin policy. The coverage signal is model-declared and citation-gated, not an independent semantic proof; false sufficiency classifications remain possible. Native-app settings need follow-up. Do not mark the full privacy feature complete until the patch is integrated into the full checkout and API/browser verification runs against a disposable database.
- **Next exact action:** integrate these local changes into the complete `AI-Operating-Layer` checkout on the intended branch; run the new migrations and focused privacy/share/support-access API regressions only against a disposable PostgreSQL instance; then exercise consent grant, expiry, revoke, cross-user access denial, the admin panel, and shared online-search preferences in the browser. Confirm the configured app clients use the same per-user preference before release.

#### Browser-session expiry and persistence preference — local continuation, 2026-12-02

- Added migration `0084_browser_session_persistence.py`, with explicit browser/native/legacy session classification and an audited one-time persistence decision. New web sessions expire absolutely after one hour. The checkbox extends that browser session to at most 30 days; native session lifetime stays on its existing policy. Legacy rows are classified only after a valid cookie proves ownership.
- Added cookie-only persistence read/update routes and a signup verification route that opens the browser session. Browser access tokens are capped at the absolute session deadline; cookie `Max-Age` follows the same remaining lifetime. Browser refresh rejects native sessions, and native refresh rejects browser sessions.
- Updated website chat and dashboard sign-in to use challenge-bound eight-digit codes, HttpOnly cookie refresh, in-memory access tokens, server-backed persistence preference, 20-second prompt, automatic refresh, absolute-expiry handling, and logout. Dashboard email login/signup now call the API rather than the old fixture verification handler. Google OAuth remains explicitly unconfigured. The dashboard still contains representative sample-data screens and its manual connector prototype.
- Added the personal online-research consent toggle to dashboard Settings. It reads/writes the same `online_search_enabled` per-user preference as web chat, defaults off, updates its confirmation copy in Persian/English, and reverts the checkbox if the API save fails. Backend chat returns a scope notice specific to the user's choice and the workspace's `disabled`, `ask_every_time`, or `preauthorized` policy. Partial-evidence insufficiency now uses a model coverage marker, with missing marker/citations failing closed; independent semantic verification remains open.
- Follow-up static review corrected the chat's stale six-digit success message and made persistence reads lock the session row.
- **Static-only validation passed on the completed local patch:** Python AST parsing succeeded for 6 backend/migration files; Node parsed all 4 inline chat scripts and 21 inline dashboard scripts; migration metadata confirms `0079→0080→0081→0082→0083→0084`. A read-only check of `cloud-core/app/core/config.py` on `handoff/mobile-2026-12-01` confirmed the cookie-path, Secure, SameSite, and 15-minute browser access-token settings; the local auth code uses the same Secure-setting property. No tests, server, browser, database, or migrations were run. The full checkout is absent here, so deployment API-base/CORS wiring and migration integration remain unverified. No GitHub branch was changed and no deployment occurred.
- **Next exact action:** integrate it into the complete checkout and run focused session/auth, preference, and privacy regressions only against a disposable PostgreSQL database, followed by browser checks for login, signup, the 20-second prompt, one-hour expiry, remembered-session expiry, cross-tab behavior, logout, and the shared online-search toggle. Verify the configured cookie path, HTTPS/SameSite settings, CORS credentials, and production API base before deployment. Review native-app preference parity and close the remaining shared-library/admin-consent flows.

#### Evidence sufficiency and consented online fallback — local continuation, 2026-12-02

- The chat prompt now requires a first-line `SUFFICIENT`/`INSUFFICIENT` evidence coverage marker. The server strips this control marker; missing/malformed markers, empty responses, and responses without a source citation fail closed. An insufficient model answer is discarded rather than displayed as a partial factual answer.
- No authorized library topics, no matching evidence, and model-declared insufficiency now share one server-side gate. Online research is queued only when the user's persisted preference is on and the workspace policy is `ask_every_time` or `preauthorized`. At least one citation must resolve to a supplied unit before a model answer can be shown; missing, malformed, or ungrounded sufficiency declarations fail closed. Unconsulted local matches are surfaced first and do not trigger web research. Saved graph-view scope remains isolated from online fallback. Research gaps are pinned only to currently authorized topics, not stale revoked shares. A completed online research run gets one re-answer pass and cannot recursively enqueue another request.
- Added an owner-scoped research-request detail endpoint and chat controls to approve/reject `ask_every_time` requests, cancel active requests, poll status, and refresh the conversation after a new answer is recorded.
- **Static-only checks passed:** Python AST parsing for `chat_service.py`, `chat_research_service.py`, and `api/v1/chat.py`; inline JavaScript syntax parsing for 4 chat scripts and 21 dashboard scripts. No tests, server, browser, or database were run. The agent-auto-router PowerShell script is not present in this partial snapshot. No branch, commit, push, migration, or deployment was changed/performed.
- **Known limitation:** coverage classification is an explicit model judgment plus citation presence; it is not an independent semantic entailment check. A false `SUFFICIENT` classification is still possible. The full checkout and production API/CORS configuration are also unavailable here.
- **Next exact action:** integrate into the complete checkout, add focused disposable-database regressions for no topics, no matches, partial evidence, missing marker, no citations, user opt-out, workspace-disabled, ask-every-time approve/reject, preauthorized start, unconsulted local units, graph-view isolation, and no recursive research; then verify the chat flows in a browser and inspect the resulting audit/request rows.

#### Online-fallback gate and regression continuation — 2026-12-02

- Corrected the fail-closed gate so it cannot enqueue web research while matching local units remain unconsulted; the response now stays unknown and tells the user to narrow the question or review those sources first.
- Updated the chat test provider to emit the required coverage marker. Added database-backed regressions for default-off consent, no available topics, insufficient/malformed/uncited model output, ask-every-time approval/rejection, revoked consent before approval and during research, workspace policy denial, graph-view isolation, unconsulted local sources, user/tenant request ownership, and one non-recursive re-answer.
- Confirmed that the supplied baseline's 57 files match the current `ChatGPT` branch byte-for-byte. The executor snapshot itself has no Git metadata, pytest, SQLAlchemy, Docker, or PowerShell, so no database/browser test could run locally.
- Static checks passed: Python AST parsing for 67 files and Node syntax parsing for 31 JavaScript scripts. The new focused backend tests are ready for the repository's disposable PostgreSQL GitHub Actions job; its runtime result is pending.
- **Next exact action:** push this reviewed patch to `ChatGPT`, inspect Backend CI, Client suite CI, and browser harness results, correct any failures, then rerun the affected checks before considering the online-fallback slice verified.

#### GitHub push and CI runner result — 2026-12-02

- Pushed the 55-file patch to `ChatGPT` as commit `d9806daf9932b967eb0e5d2127b7de66f59fb78a`; the prepared Git tree was checked against every changed local blob before the branch ref moved. This also updates the existing `ChatGPT` → `main` pull request #9.
- Backend CI run `46866340142` (run 233), Client suite CI `46866339909` (run 46), and WordPress plugin CI `46866339954` (run 82) all ended with workflow conclusion `failure`. Their jobs had no steps, no assigned runner, and no downloadable logs; GitHub returned `BlobNotFound` for job logs. Rerunning the failed jobs produced the same pre-step failure.
- **FACT:** these Actions runs did not execute pytest, browser E2E, Rust, package, Compose, or WordPress tests. The failure is at job startup; it is not evidence that the code tests passed or failed.
- Static checks remain green: Python AST parsing (67 files) and JavaScript syntax parsing (31 scripts). Local runtime tests are unavailable in this executor because pytest, SQLAlchemy, Docker, and PowerShell are absent.
- **Next exact action:** rerun the three workflows when GitHub can assign hosted runners, then address any test-level failures. Until then, the 55-file patch is pushed but the online-fallback and privacy/session runtime acceptance remains unverified.

### Client CI platform sync — 2026-12-03 (Asia/Tehran)

- On `ChatGPT` at `ef11b2ad`, `node apps/shared/scripts/export-platforms.mjs --check` found 20 outdated copies of five shared app files. The client unit suite had 41 passes and one failure. The project generator refreshed the four platform folders. Both parity checks and all 42 unit tests then passed on Node 24.22.3 in a snapshot verified against Git blob hashes.
- PR #14 at `ee25cd1a` passed the same two parity checks and all 42 client unit tests. Its workflow YAML parsed and the three package size and signing scripts passed Bash syntax checks.
- The latest observed hosted attempts on PRs #9 and #14 recorded no runner and no job steps. The reason remains unknown. Check the new Backend, Client and WordPress runs on `ChatGPT` and rerun PR #14 once GitHub can assign runners. Hosted builds and backend runtime verification are pending.


#### P12 budget reconciliation — 2026-12-03 (Asia/Tehran)

- Implemented visibility_service.reconcile_budget() and period_bounds(). The repair locks one tenant/period budget, rebuilds period_spent from committed VisibilityTest cost rows using created_at (so imported historical tested_at values do not move a charge between billing periods), updates last_reconciled_at, and records an audit event.
- Added owner/admin-only POST /api/v1/visibility/budget/reconcile, optional strict YYYY-MM selection, and regressions for drift repair and malformed period keys. No migration is needed because last_reconciled_at already exists in 0012_ai_visibility.py.
- Static validation is performed before push. Runtime PostgreSQL/API tests remain pending because hosted Actions jobs are failing before runner allocation; this is not evidence of a test-level failure.


#### Evidence review-state flag — 2026-12-03 (Asia/Tehran)

- Corrected Evidence lifecycle semantics: only VERIFIED and REJECTED are human decisions; DRAFT and PENDING_REVIEW now remain human_reviewed=False, including when an already-reviewed row is moved back into a queue state.
- Kept the existing review endpoint and dashboard contract, updated its audit payload/schema description, and added a regression covering both queue states.
- Static AST validation is performed before push. Runtime PostgreSQL/API verification remains pending until GitHub assigns Actions runners.


#### Document conversion history — 2026-12-03 (Asia/Tehran)

- Added GET /api/v1/documents/conversions with pagination, status, current-only, review and source/document filters. Results are joined through Source ownership and organization IDs, so the org-wide history cannot expose another user's or tenant's documents.
- Added a compact conversion-history response that excludes raw provider output and filesystem paths, plus a sortable DocumentConversion allow-list and tenant-isolation regression.
- Static AST validation is performed before push. Runtime PostgreSQL/API verification remains pending because GitHub Actions still fails before runner allocation.


#### Dashboard conversion queue wiring — 2026-12-03 (Asia/Tehran)

- Rewired the Dashboard Processing and Succeeded cards to the live conversion queue instead of the Sources status filter.
- Added the owner/tenant-scoped `processing_state` filter to `GET /api/v1/documents/conversions` (including comma-separated state groups); the Processing screen now supports queue/review list mode and keeps the existing per-document detail route.
- The Dashboard waiting-on-a-person values are populated from `/dashboard/summary`; visibility figures are populated from the tenant-scoped `/visibility/aggregates?days=30` contract, while Coverage honesty remains explicitly Not available because no valid aggregate contract exists yet.
- Added the account-level `online_search_enabled` control to Dashboard Settings using the same `GET/PUT /users/me/preferences` contract consumed by the native clients; it defaults off and is reset to off with the account-preference reset.
- Static validation is performed now; PostgreSQL/browser/E2E execution remains intentionally deferred to the laptop.



### Dashboard menu audit — 2026-12-06 (Asia/Tehran)

- Reviewed the live dashboard navigation in `visual-harness/index.html`: 31 sidebar links all map to existing screens among the 47 screen sections. The two disclosure controls reference existing submenu IDs and have keyboard/click handling. This is a source-structure audit, not a browser interaction run.
- Account menu actions are Settings, Admin console, Language, Get help, Upgrade plan, Get apps and extensions, Learn more, and Log out. The Admin console link was not role-gated although its destination was. Added the same platform-admin gate to the link and preserved its flex row display for platform admins. Updated `visual-harness/e2e/admin.js` to assert sample, organization-admin, and platform-admin visibility.
- Source-driven knowledge update is present in the live harness and backend: stored-text sources can be selected, an update is queued, and the completed run produces a new knowledge version and history entry. The static `website/dashboard` prototype has no equivalent update flow; do not describe that prototype as verified.
- Platform user detail is live-wired for scoped user data, sources/files, knowledge, support audit history, sessions, and session revocation. Password reset, email, complimentary-plan, and credit/refund workflows remain open under `V5-admin-user-actions`.
- `V5-admin-billing` remains hidden because its screen contains sample balances and placeholder actions and lacks a global admin billing read/action contract. `V5-admin-trash-sample` is a hidden client-only demo; live user trash is separate. `V5-add-source-research` and `V5-add-source-ui-merge` remain open.
- Commit `6ceb3004e4a50892abca3c677f9509dfdfa2f5ea` contains the role-gate fix and regression assertions. The regression and all other tests were not run in this turn; execution remains deferred to the laptop.
- The commit's Backend CI (run 367) and WordPress plugin CI (run 216) both reported failure. GitHub returned no job steps and log downloads returned `BlobNotFound`, so the cause is unknown; do not attribute either failure to this UI change without logs.

Next: continue the open dashboard debts with backend contracts and real UI actions; keep demo-only billing/trash hidden, and inspect/retest the CI runs when GitHub exposes job steps or logs.


### Live admin-detail fixture correction — 2026-12-06 (Asia/Tehran)

- Removed the generic DEMO DATA notice from the live admin user-detail screen; the page reads the selected user's data from the platform or organization API and was incorrectly receiving a static-fixture warning.
- Added an E2E regression assertion that the connected platform-admin detail screen has no visible fixture notice. Commit: `faf374e8c573466bebfbb177326afdeca7fb150a`.
- Tests remain unexecuted pending the laptop. The latest hosted Backend CI (run 371) and WordPress plugin CI (run 220) failed again with job summaries but no steps; log downloads returned `BlobNotFound`. Failure causes remain unknown.


### Wallet finance and history restore checkpoint — 2026-12-06 (Asia/Tehran)

Code checkpoint: `683ac973fa051388b5b87f7700a1b633f9fcb9bc` on branch `ChatGPT`.

- The source flow accepts URLs, plain text and uploaded files, including image inputs; extraction depends on the configured document/OCR providers and still needs runtime verification for each deployment.
- Knowledge history stores metadata and graph snapshots. Restore selects a saved point and writes a new head/version; it does not rewrite the audit trail. Incomplete legacy snapshots and shared graph rows fail closed instead of claiming an exact restore.
- Wallet funding, withdrawals, monthly renewal requests, in-app notices and append-only ledger entries are wired to the AI Core APIs and the dashboard. The ledger supports type filters, pagination and server-computed balances after each row.
- Wallet balances are organization-scoped and shared by organization members. A top-up is credited only after authorized manual verification; withdrawal funds are held and released/posted through distinct ledger events.
- The recurring renewal check and finance-notification email dispatcher are scheduled in Celery beat. Scheduled emails require migrations 0086/0087, a running worker and beat, and configured SMTP. No card/bank gateway or automatic card renewal is configured.
- The current export is a reviewable page of up to 200 ledger rows; select later offsets for subsequent pages.
- Tests and browser interaction were not run in this turn. Migration, worker, SMTP, source extraction, restore and wallet flows remain pending deployment verification.

### Renewal terminal-state correction — 2026-12-06 (Asia/Tehran)

- Commit `5fffaac4ef0b4bc361db12b4aa1601b538a8254f` on `ChatGPT` updates the renewal period after a monthly request is completed, rejected, or cancelled. It advances only when the plan still points at that request's billing period, preventing a scheduled task from recreating the same terminal request every hour. Each advance writes an audit event with the previous/next due time, outcome, and finance-request ID.
- No tests or browser runs were executed, per the laptop-verification constraint. The focused wallet tests and real database migration/renewal flow remain unverified.
- Backend CI run 432 and WordPress plugin CI run 281 for this commit both failed. The backend jobs were “Deployment stack (docker compose)” and “test”; the plugin job was “WordPress plugin tests.” GitHub returned empty step lists and each log download returned `BlobNotFound` (404), so the failure cause is unknown and cannot be attributed to this change.
- Latest wallet code checkpoint is `5fffaac4ef0b4bc361db12b4aa1601b538a8254f`; the cursor and debt-register updates are later documentation commits on `ChatGPT`. Wallet behavior and activation prerequisites from the preceding wallet checkpoint still apply: shared organization balance, manual funding/payout reconciliation, migrations 0086–0087, Celery worker + beat, configured SMTP, and no card/bank gateway. URL/text/image extraction and history restore also still need deployment-level verification.

### Wallet idempotency ownership guard — 2026-12-06 (Asia/Tehran)

- Commit `8f430ec00d67444874f53ddd83d5743e674d8d68` scopes both finance-request idempotency lookups to the requesting user. Reusing another member's key now returns the same generic 404 as a missing request.
- No tests were run. The focused privacy regression and wallet suite remain pending laptop verification.

### Wallet renewal lock ordering — 2026-12-06 (Asia/Tehran)

- Commit `5b8d10455ac69030be4ee43d9b9c67c13e7c8d76` makes due-renewal checks acquire the wallet lock before locking the plan, matching plan edits and finance reviews. It rechecks the plan after waiting so a concurrent edit cannot create a stale renewal request.
- No tests were run. The concurrent scheduler-versus-plan-edit case remains pending database verification.

Next: on the laptop, add and run the cross-member idempotency and concurrent renewal regressions with the focused wallet suite; then run the browser wallet/history/source flows, apply migrations 0086–0087 to a disposable database, verify renewal and email delivery with Celery/SMTP, and inspect CI logs when GitHub exposes runner steps. Keep deployment/runtime behavior unverified until these checks pass.


### Knowledge source update change detection — 2026-12-07 (Asia/Tehran)

- Commit `5dd243b277f31b3fcf9dc64a68ee0538d804bfb8` on `ChatGPT` adds per-document input fingerprints to KTP extraction items and migration `0089`.
- The fingerprint covers source/document identity and titles, language, stored content hash, current conversion identity/output hash, and one shared extraction prompt version. The update-source listing filters documents whose full item set completed for this Knowledge Object with the same fingerprint. The direct create-job APIs reject an unchanged document already processed; changed source content or a changed current conversion yields a new fingerprint.
- Version/audit snapshots retain fingerprints only for documents whose every job item completed. Failed or incomplete documents remain eligible for a later update. Source listing and job creation continue to enforce document ownership and Knowledge Object ownership.
- Manual code review only. **No tests were run and migration 0089 was not applied.** The current source pipeline requires extracted nonempty text; image or other binary sources without extracted text are not eligible yet. URL/file/image extraction must be verified through their individual ingestion/conversion paths.
- Next exact action: after laptop access, apply migration 0089 to a disposable database and run focused tests for unchanged, edited, converted, partially failed, and repeated documents; then verify the dashboard empty state when all sources have already been processed.


### Production dashboard source-update control — 2026-12-07 (Asia/Tehran)

- The authenticated live dashboard at `website/dashboard/index.html` now adds a source-update panel to each Knowledge Object detail. It loads only new/changed documents from `GET /knowledge/{id}/update-sources`, lets the owner select documents and a routing policy, submits to `POST /knowledge/{id}/updates`, and shows recent update jobs and version outcomes.
- The empty state now correctly says no new or changed documents with extracted text are available, covering both a knowledge object with no eligible sources and one whose current sources were already processed.
- This UI change is code-reviewed only; no browser test was run.
- GitHub Actions for the preceding code and cursor commits (Backend CI runs 453/455 and WordPress plugin CI runs 302/304) failed before assigning a runner: every job had runner ID 0, no steps, and no downloadable logs. A rerun of the latest Backend and WordPress jobs produced the same empty-step failure. This does not identify a code failure. The CI runner availability remains unresolved, so no passing CI evidence is available.
- Next exact action: restore/confirm GitHub-hosted runner availability and rerun Backend and WordPress CI; then apply migration 0089 and verify source updates, point restore, user-owned wallet requests, renewal, notifications, and the platform-admin legacy-allocation flow in a disposable database and authenticated dashboard. General cross-organization finance review remains open; migration 0096 has already resolved the user-versus-organization wallet model in code.


### Knowledge history restore control — 2026-12-07 (Asia/Tehran)

- The live dashboard Knowledge detail now includes a collapsed history panel backed by `GET /knowledge/{id}/history-points` and `POST /knowledge/{id}/restore`.
- The selector displays saved local date/time, Knowledge version, graph version, and change summary. Restore sends the selected pair plus expected current heads, confirms the action, reports the newly appended head, and reloads history. Version-zero points without a restorable Knowledge snapshot are disabled.
- The backend preserves earlier history and can reject legacy snapshots or concurrent changes without applying a partial restore. The UI shows those API errors. No browser or database test was run.


### Wallet dashboard and finance review — 2026-12-07 (Asia/Tehran)

- The live Payment screen in `website/dashboard/index.html` now reads the wallet, reservations, ledger, finance requests, renewal settings and notifications from `/api/v1/billing`. It submits manual top-up and withdrawal requests, saves monthly renewal settings, cancels the user's pending requests, marks notifications read, and paginates ledger history with server-side type filters.
- The Admin billing screen reviews organization member finance requests while showing the signed-in administrator's own user-scoped wallet and ledger. Platform admins can search platform-wide user wallets and explicitly allocate frozen legacy balances to an active user in the same organization. General cross-organization request approval, payouts and ledger actions are not implemented.
- Current rails are manual requests with verified external references; card processing and downloadable invoices remain unavailable. Migration 0096 and the wallet service implement one spendable wallet per user. Legacy rows with no owner stay frozen until explicit allocation; verify migrations and financial behavior against a disposable database.
- No tests or browser verification were run. The previously observed GitHub Actions jobs ended before runner assignment with no steps/logs; check the newest commit after push. Do not mark the finance flow verified until the migration/runtime and permission cases pass.


### Platform-administrator support workspace — 2026-12-07 (Asia/Tehran)

- The live Users dashboard now searches platform accounts by user ID, email, name, or organization and opens a user-ID scoped workspace. The account list and support APIs require a database-checked platform-admin grant.
- The workspace reads profile and library structure, sources and their documents, extracted Markdown and retained originals, paged Knowledge claims/evidence/source/document provenance and versions, chat transcripts and private chat uploads, session history, and the support-access audit. It can add/edit/upload/archive/restore/delete sources; create draft Knowledge, edit its metadata, and archive it; delete a conversation through the shared cleanup service; and revoke user sessions.
- Cross-account reads and changes are audited without copying content into the audit record. User consent is not required for this platform-admin path, matching the owner's current access policy.
- Not every account surface is represented yet: user AI profiles/routing settings, wallet finance review across organizations, claim/evidence authoring and graph relationship management remain open. A separate Admin billing panel now reads the platform wallet directory across organizations; that endpoint and panel are read-only.
- No tests, migrations, or browser checks were run. The added UI/API wiring is committed implementation, pending runtime verification.
- Latest push CI on the previous head ended with Backend CI run 461 and WordPress plugin CI run 310 failed; GitHub returned no step summaries or job logs. This does not establish a code failure. Recheck runner allocation on the new commit before interpreting CI.


### External support channels — code committed, provider setup pending — 2026-12-07 (Asia/Tehran)

- Remote branch: ChatGPT. Support-channel implementation commit: d3a576dd1181231ee2c98273660e84bff2930bc3 (parent 3a5173932895d6285eb6bb75c362008d3b97dae8).
- Added migration 0092_support_channels, channel-link and one-time-token models, a durable outbound outbox, Telegram and WhatsApp webhook handlers, deployment documentation, bilingual dashboard controls, and server-only provider settings. The existing support ticket remains the canonical thread; external messages appear in its transcript, and dashboard replies are queued back to the linked channel.
- Account pairing is authenticated and short-lived (10 minutes). Telegram webhook secrets and WhatsApp HMAC signatures are validated. Provider message IDs are deduplicated. WhatsApp free-form replies are blocked outside the 24-hour customer-service window unless an approved template is configured. The dashboard exposes user link/unlink controls and a platform-admin setup/delivery status panel with retry.
- Channel messages are text-only; attachments stay in the authenticated dashboard inbox. Provider API delivery is at-least-once across worker crashes, so a rare duplicate is possible if the provider accepted a message before the result was committed.
- Static checks in this session: Python AST parsing passed for 11 changed Python files; JavaScript parsing passed for the dashboard support script. No project tests, migrations, browser checks, or real provider messages were run. Runtime status is UNKNOWN.
- The remote branch head was checked before the commit. This scratch workspace did not contain the repository checkout, so no local Git working-tree status was available. Agent-auto-router could not run: PowerShell and its script were unavailable here, and no router/Graphify tool was connected.
- Next exact action: set the provider secrets and PUBLIC_BASE_URL in the deployment secret store; register the provider webhooks using the URLs shown in the admin status panel; apply migration 0092 to a disposable database; then run the focused API, migration, dashboard and real test-account message checks on the laptop. Do not mark the integrations live until messages and replies are observed end to end.


### CI runner allocation recheck — 2026-12-07 (Asia/Tehran)

- Code commit d3a576dd1181231ee2c98273660e84bff2930bc3 triggered Backend CI run 467 and WordPress plugin CI run 316. Both concluded failure. Backend jobs test and Deployment stack (docker compose), and the WordPress plugin tests job, had no step summaries or log URLs. The steps API returned empty lists; log downloads returned 404 BlobNotFound.
- The handoff-documentation commit d593dcc163e0e6019691480ab325eb5ddd7e1804 triggered Backend CI run 469 and WordPress plugin CI run 318 with the same empty-step / missing-log result. These runs did not execute project assertions; the cause remains unknown and cannot be attributed to this code.
- No local project tests, database migrations, or browser tests were run. The next action is to inspect/rerun the latest hosted workflows when GitHub assigns a runner and provides job steps/logs; then run the focused integration checks on the laptop.

### External support channels — media continuation — 2026-12-07 (Asia/Tehran)

- Remote branch `ChatGPT`: media implementation commit `3a79440075a25b8569c9e77c25ee097420b0f770`, parent `276e4eb70e9eb7e6e0135e8c2ef8e784955505cc`. It extends the existing private ticket attachment model/store; no migration was added.
- Incoming Telegram documents, photos, videos, audio, voice notes and animations, plus WhatsApp images, documents, videos and audio, are downloaded only after webhook verification, duplicate checks and active-link checks. The provider URL is restricted to HTTPS provider hosts, bytes are bounded to 5 MiB, and WhatsApp SHA-256 is checked when provided. Media is attached to the canonical support transcript in the existing owner-scoped store.
- Admin reply attachments are integrity-checked and delivered through the existing outbox. Telegram sends files as documents. WhatsApp uploads the media and sends a media message only in the 24-hour service window; text templates do not send media. Partial multi-part delivery can cause duplicates on retry and is documented.
- Dashboard copy and `docs/support-channels.md` now describe supported media and the 5 MiB limit. Existing text-only callers retain their service result shape.
- Static check: Python AST parsing passed for the three changed Python modules. Ruff is unavailable in this environment (`No module named ruff`). No project tests, migration, browser test, or provider request ran; runtime/provider status remains UNVERIFIED.
- CI for this commit: Backend push run 479 and PR run 480; WordPress push run 328 and PR run 329; Client suite PR run 193. All concluded failure within seconds. The PR-run retry (attempt 2) also failed; the six failed jobs reported empty step lists and null log URLs, and log downloads returned 404 `BlobNotFound`. This is not a passing CI result and does not expose a code assertion failure.
- Next exact action on the laptop/deployment: apply `alembic upgrade head` (includes the existing channel and attachment migrations), configure server-only Telegram/Meta credentials and webhook URLs, run focused webhook/attachment/outbox API and migration tests, then verify text and media receive/reply with linked test accounts. Include duplicate webhook, unlinked sender, oversized/bad media, hash mismatch, storage rollback, retry/partial delivery, and WhatsApp outside-window cases. Do not mark the providers live until end-to-end sends and replies are observed.

### KTP unmatched-entity creation — 2026-12-07 (Asia/Tehran)

- Remote branch `ChatGPT`: implementation commit `505cf3cc57b7ab1d44ff9274b4bad8dfde7800f4`, parent `ad23757dcaf35a92dd04bec7bbb98954aead9bce`.
- Added a user/editor workflow for an unmatched KTP entity name with no similar candidate: the backend derives the exact name from the saved KTP claim, checks the package's unresolved names, refuses ambiguous local IDs, exact duplicates, and newly available similar candidates, creates an Entity with a required review note, records an immutable review event and audit entry, then reprocesses the package with the decision ID for idempotency.
- Added a candidate-list endpoint and bilingual dashboard form. Entity creation reuses the established entity service and graph-version snapshot path; its optional deferred commit lets the Entity, review decision, and reprocessed package share the ingestion transaction. No schema migration was added.
- Static checks: Python AST parsing passed for the new schema, entity service, resolution service and API module; the dashboard script containing the new form passed JavaScript parsing. No project tests, database migrations, browser checks, or provider requests ran, per the owner's request to defer tests to the laptop.
- CI for this code commit: Backend push run 501, WordPress push run 350, Client suite PR run 204, and WordPress PR run 351 concluded failure. Every queried job returned an empty step list; log downloads returned 404 `BlobNotFound`. Combined commit status had no status rows. This is not a passing CI result and does not expose a code assertion failure.
- Reverified the existing relationship vocabulary at `cloud-core/app/graph/relationship_predicates.py` and its API/schema/service: registry version 1.0.0, endpoint-pair validation, disabled causal writes pending evidence and human review, and claim projection filtering already exist. The older 2026-11-28 comparison above that lists these as open is superseded by the later Step 1 record and this verification.
- Next exact laptop action: run the focused KTP entity-resolution and relationship tests against the disposable PostgreSQL container, then the knowledge-detail browser harness. Do not mark runtime behavior verified until those results are received. The provider webhooks still need deployment secrets and end-to-end account checks as recorded above.

### 2026-12-07 — Restore, payout and release handoff

Restore rejects version pairs that never coexisted. Wallet payout completion checks for reuse of a completed payout reference under the wallet lock. Download pages using release-links.js read releases.json; populate only with available official artifacts. Client packaging, publication, database tests and browser acceptance remain unverified. No project tests run.

### Dashboard audit — 2026-12-08 (Asia/Tehran)

- Reviewed the canonical `visual-harness/index.html`, the distinct `website/dashboard/index.html` snapshot, and current support/chat API routes.
- Added the live bilingual support inbox to the canonical harness and aligned its support script with the website snapshot. It preserves an open thread/draft during polling, opens a new ticket transcript after creation, keeps the command workspace separate, and localizes the Inbox heading/state.
- Confirmed source-level access rules: support-ticket/message delete routes and chat-conversation deletion require the platform-admin role; user ticket closure is allowed only after a support reply. The UI mirrors those rules and disables replies on closed user tickets.
- Removed the stale fixture-only Inbox label, fixed one duplicate HTML ID, anonymized static contact/identity fixture values, and clarified live API prerequisites in `visual-harness/README.md`.
- Static checks: 47 canonical screens, 32 navigation targets, zero missing targets/duplicate IDs; modified support JavaScript parsed with Node. No project tests, CI, database, migrations, or browser checks were run.
- Full audit and open items: `docs/project-closure/DASHBOARD_AUDIT_2026-12-08.md`. Runtime status remains unverified. The per-user wallet model is already implemented in migration 0096, the wallet model/service, and the platform-admin allocation API; the earlier organization-shared wording in this cursor is superseded. The latest dashboard pass wires explicit legacy-balance allocations into both dashboard snapshots, with same-organization active-recipient filtering, amount/reason confirmation, idempotency, and an audit-backed server endpoint. Historical ownerless balances remain frozen unless an administrator explicitly allocates them.


### Dashboard wallet correction — 2026-12-08 (Asia/Tehran)

- Corrected the previous wallet report: migration 0096 and the user-owned wallet service were already present on `ChatGPT`; the remaining UI gap was explicit allocation from frozen null-owner legacy wallets.
- Both dashboard files now show separate user-wallet and frozen-legacy tables with independent pagination. The support Inbox appears in both screen pickers, and the website page-section form no longer collides with the command-workspace page selector. The platform-admin allocation flow searches active accounts, filters to the legacy wallet's organization, requires a selected recipient, positive amount, reason, and confirmation, and uses the existing idempotent audited allocation endpoint. No automatic balance movement was added.
- The signed-in administrator's ordinary wallet screen is now described as personal; organization-level finance requests are separately labeled.
- Static parsing passed for every inline JavaScript block in both dashboards. The canonical screen picker covers all 47 screens and the website picker covers all 52; no duplicate IDs, duplicate picker entries, or unresolved navigation targets remain. The website page-section editor's duplicate `ws-page` ID was corrected. No project tests, browser/API run, CI, migration, or database operation was performed.
- Audit: `docs/project-closure/DASHBOARD_AUDIT_2026-12-08.md`. Runtime status remains unverified.
- Next exact action after this code is committed: later, on the laptop, verify migration 0096 and test user isolation, same-organization allocation, authorization, idempotent replay, insufficient funds, currency mismatch, and refresh behavior. Do not call the dashboard operational until those checks pass.

## Owner Preview and directory migration

- Operational browser files moved to website/web-app. The old entry forwards query and fragment on the same origin. The test harness moved to ui-test-harness. Shared client checks passed 48/48 and harness static checks passed 33/33. Repository ownership is documented in docs/REPOSITORY_MAP.md.
- Preview tooling and secure credential retrieval are under tools/owner-preview. Browser authentication and full native acceptance remain separate verification gates.
- Live preview and migration results are in [Owner Preview and directory migration](../../release-artifacts/verification/OWNER_PREVIEW_AND_DIRECTORY_MIGRATION.md).
