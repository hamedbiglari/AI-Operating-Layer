# AIOL MEMORY — single source of truth

<!-- Sole authoritative narrative memory. §3 SHA is a branch-specific
     integration snapshot, not a universal cross-branch equality gate.
     Validate real code state by Git ancestry and §3.1; an older SHA or
     a different branch alone is not drift. -->

<!-- AIOL_RECONCILIATION_2026_11_21_V2 -->
> **Cross-agent implementation status (locally reverified against both HEADs):**
> The commits `fe3eba8`, `be691cf`, `3a76d69`, `85d489c` and
> `4bf1b36` are ancestors of both agent branches. F-1 owner-only reads and
> F-2 retention/deletion have committed implementations. Historical G2/G5
> observations and old test gaps must be rechecked against current code.
> This evidence does **not** establish an independent security audit,
> complete regression coverage, production migrations, or deployment.
> Git history, current tree and test evidence take precedence over an old
> snapshot SHA. Do not overwrite either agent's skills, graph or instructions.

## 0. How to use this file (read first)

Before work: verify the intended agent branch, Git root, known/clean
worktree, upstream and relevant handoff commit ancestry. Read only
relevant changes and memory sections. If supplied status is recent and
unchanged, reuse it rather than requiring another full drift audit. Do not
block solely because the branch HEAD differs from the §3 checkpoint, because
a merge commit is newer, or because another branch has a different HEAD.
Block on missing expected commits, unknown local edits, unsafe divergence or
conflicting evidence; never reset/force-push. Git history, the current tree
and verified test evidence determine implementation truth. Preserve project
decisions and debt, and treat historical records as historical.

The planning assistant may request focused local Git evidence when necessary.
Do not insist on running Claude Code or Codex simply to check repository state.

Historical audit command (includes merge commits even if code is unchanged):
`git log --format='%h %s' | awk '$2 !~ /^docs/' | head -1 | cut -c1-7`
It is NOT a global handoff gate or a last-substantive-code detector.
At session end, update only relevant state and handoff fields; do not
regenerate the whole file or overwrite historical decisions.

## 1. Project identity

- Repo: C:\Users\Hamed\Downloads\AI-Operating-Layer-RESTORED
- Branch: v5-implementation
- Stack: FastAPI backend (cloud-core/app) + single-page HTML harness
  (visual-harness/index.html, 13,377 lines, edited directly)
- Goal: wire 52 mock screens to real backend, translate to Persian,
  lock translation coverage in CI.
- Language: Persian for explanation, English for code/commits.
- Environment constraints: see §10.4.

## 2. Working rules (do NOT re-derive, do NOT relax)

### Process
1. CI-first: diff → user approves → commit → push → CI green → next.
   Never commit before showing the diff.
2. Small shippable commits: one concept each. Backend commit before the
   frontend that consumes it.
3. No force-push. Amend before push only.
4. Long diffs truncate in chat. Ask Claude Code for ~30-line snippets.
5. Test rule: new tests must FAIL pre-fix and PASS post-fix. Prove by
   stashing the fix, running, restoring, running again.
6. No schema change without asking. No touching billing/auth/payments.
7. Deferred features → docs/ai-context/DEBT_REGISTER.md
   {name, description, status: OPEN, category}. Never in code comments.
8. This file updated ONLY at end-of-session, as its own docs commit.

### Persian / i18n
9. Build Persian strings from explicit codepoints (chr() /
   String.fromCharCode()). Verify with check-persian.js round-trip.
   Never trust chat display — bidi reverses.
10. Two-check gate before any UI commit:
    node visual-harness/check-persian.js → exit 0
    node visual-harness/i18n-coverage.js --require <screens> → 0, exit 0
11. i18n-coverage.js has TWO checks: (a) --require per-screen 100%;
    (b) every literal AIOL_I18N.set template must have an FA entry,
    ACROSS ALL SCREENS. English-first partial wiring fails CI.
12. AIOL_I18N.set is used for fixed strings AND templates with runtime
    values. Use it whenever the string must be translated and the
    observer cannot reach the node (e.g. detached elements, values set
    after mount). For static node text the observer can see, plain
    textContent is sufficient. Do not treat the two paths as exclusive.
13. keepSpace() must not prepend source-leading space when translation
    starts with Persian comma/semicolon/question (، ؛ ؟).
14. .identifier class skipped by i18n-coverage.js (application/pdf, etc.
    are identifiers, not UI text).
15. Auto-isolation: no FA string combines manual FSI/PDI with {arg}
    templates. Literal HTTP codes wrap in \u2068…\u2069; template args
    get isolation from arg() automatically.

### Sample vs Live
16. Sample-mode content is preserved; live mode mounts over it
    (CSS body[data-live="on"] or data-live-wired). Sample re-insertion
    JS must early-return when body.dataset.live === 'on'.

### Backend / tests
17. Overview aggregates follow /dashboard/summary + /knowledge/overview
    pattern: single batch endpoint, no per-row calls.
18. Local backend tests: DATABASE_URL=postgresql+psycopg://aiol:aiol_dev_password@localhost:5432/aiol
    (default hostname `postgres` only resolves in Docker Compose).
19. For automated tests hitting Postgres locally, start only aiol_postgres
    container (not full compose).
20. Long test commands: append --durations=20 and PowerShell beep for
    automatic audible completion.
21. CI is authoritative for full backend suites (local Windows is slow
    and memory-heavy). CI uses pgvector/pgvector:pg16.

### Feature review (owner requirement, permanent)
22. Feature review questions. Every non-trivial feature answers these four
    questions in its report BEFORE the commit. Non-trivial = any change to
    runtime behaviour, schema, API or auth; docs-only and typo fixes are
    exempt. Answers go in the commit body (short form) and in the report
    to the owner (full form). A feature that ships without them is
    incomplete, whether or not its tests pass. Four questions only; a
    fifth is proposed to the owner, never added unasked.
    (1) Security: is it built the most secure way? What attack surface
        does it add or change? What was considered and rejected?
    (2) Efficiency: is it the most efficient way? Cost (queries,
        requests, CPU, payload size)? Is there an obvious cheaper
        approach not taken?
    (3) Blast radius: what does it break elsewhere? Every caller, test
        and contract touching the changed code, and what was checked.
    (4) Tests before ship: the failure modes that need coverage (not
        "the tests we wrote"); any uncovered mode is named, with why.

## 3. Repository state (verifiable)

- sha (integration snapshot; not global branch anchor): 6ad03cc
- branch: Claude; integration baseline main@6ad03cc
- working_tree: clean at 6ad03cc per owner's PowerShell verification;
  check it again before editing. No current test result is implied.
- historical v5-implementation checkpoint: 2243583; it is not a universal
  sync gate, and the live branch and worktree must be verified with Git.
- historical environment/test note at 2243583: F-1 code/tests and memory/debt
  were modified, but tests were not run in that environment because it lacked
  pytest/SQLAlchemy. Later focused F-1 verification at 5fa8e4c reported 14
  chat-privacy, 10 F-1 gate and 1 migration tests passing; this does not prove
  full F-1/F-2 coverage or production deployment.
- Historical CI and commit evidence (snapshot from earlier phases; not current CI):
- last_ci (GitHub API, actual):
  - 4226539 green: Backend CI (test, Deployment stack) and Client suite CI (7 jobs, incl. the live
    emailed-code sign-in). 11cbde0 and 2160dc9 have no runs; ancestors of 4226539, covered by its run.
  - 8e99e67 green: Backend CI only ran (no other workflow triggered; the PHP tests had no CI job yet).
  - 78d2d11 green: WordPress plugin CI (first CI run of the plugin tests) and Backend CI.
  - d4e8970 .. 2243583: see the v37 report and commit history; no CI was run for this working-tree change.
- last merge commit: "merge: native apps and Device Intelligence into
  v5-implementation" @ 6965956
- last code commit: "fix(chat): keep the question out of the AI job goal" @ 2243583
- last fix commit: "fix(auth): archiving a site disconnects its WordPress installation" @ d4e8970
- last committed docs (before this uncommitted session): "docs(memory): Rule 22, feature review questions" @ 731ff73
- OPEN count rule: a row is OPEN when its Status cell starts with OPEN (bold-insensitive; whatever follows
  is commentary). Do not re-litigate. Count at 2243583: 59.
- F-1: IMPLEMENTED in fe3eba8 (reapplied durable owner-read privacy);
  targeted local tests reported 25 passing at 5fa8e4c. Follow-up security
  regression work in 6829261 and 4bf1b36. Full independent security
  audit/production rollout not verified by this memory.
- F-2: IMPLEMENTED IN CODE in be691cf (2026-11-19), including chat
  deletion/retention, saved knowledge, upload and research provenance,
  archived audit/financial/execution records, migrations 0062–0068,
  and tests. Follow-up fixes 3a76d69, 85d489c and migration 0069.
  Do not equate presence of code/tests with complete independent audit,
  full F-specific test execution or production deployment. No new
  F-1/F-2 implementation should be started without an evidence-based gap.

## 3.1 Claude ↔ Codex continuity contract

- This file alone owns narrative memory; DEBT_REGISTER.md owns technical
  debt. Git commits, ancestry and verified test evidence own code truth.
- Integration checkpoint: main@6ad03cc, present in Claude ancestry.
  Snapshot only; verify fresh HEAD before each transfer.
- Claude delivered SHA (previous checkpoint): 9312415, docs-only.
- ChatGPT delivered code checkpoint: a90d7cc, ancestral to main;
  current ChatGPT branch tip must be verified before a future handoff.
- Current lane: Claude. F-1 and F-2 have committed implementations
  inherited via main; next is targeted evidence-only verification of
  any unclosed security/test/deployment requirements, NOT reimplementation.
  Historical notes in §5 describe pre-be691cf state unless superseded.
- Handoff out: commit/push only reviewed task changes in the owning
  branch; record source SHA, changed paths, focused test result,
  blockers, next action and expected receiver in this section.
- Integration: review/CI and explicit approval for PR to main, or
  explicitly approve transfer of a specific commit. A push alone
  does not deliver code to the other agent.
- Handoff in: fetch; verify expected source SHA ancestry, target
  branch, worktree and unpublished commits before merging. If unsafe
  or divergent, stop and request a decision. Never reset/force-push
  or modify the other agent's branch.
- Track separately: current branch HEAD, integration SHA, substantive
  code SHA and test/CI status. Merge/docs commits imply no code tests.
- Minimize tokens: targeted Git diffs and memory sections; avoid
  repeated whole-repo scans, subagents and index rebuilds. Compact or
  clear context only after durable state is saved.

## 4. Completed steps (compact)

- Step 4 — Dashboard live (stat cards, /dashboard/summary). ADR-024 respected.
- Step 5 — Foundation: glossary, i18n core + Jalali, coverage scanner,
  source-char scanner. All in CI.
- Step 6 — Knowledge screen: live, bilingual, 106 browser checks,
  CI-locked 100%. Backend /knowledge/overview.
- Step 7A — Sources list: live, bilingual, 64 browser checks, CI-locked
  100%. Backend /sources/overview with counts + derived_status.
  Sub-commits 7A1..7A4a.
- Step 7B — Source detail (#screen-detail), CLOSED @ a9839dd:
  - 7B1 @ d555048 — ?id= on GET /sources/overview: 0/1 row, 404 for
    unknown/cross-org, list filters ignored when id is present.
  - 7B2a @ dc046fa (docs) — Source detail glossary, 34 rows, 28 KNOWN
    words; Reprocess has its own locked term, Retry keeps its own.
  - 7B2b-1 @ 71b9822 — 11 V5-source-detail-* debt rows; the 6 mock tabs
    hidden with data-debt-hidden (markup kept).
  - 7B2b-2 @ d4e1192 — live header from /sources/overview?id=; role read
    once per connection from GET /auth/me; no-id / 404 / 422 / network
    states; Sources list Open links carry ?id=.
  - 7B2b-3a @ 9eef37d — backend: /sources/{id}/documents rows are
    DocumentWithConversion (current_conversion {id, status,
    needs_review}; no `content`). No migration.
  - 7B2b-3b @ cff4166 — documents card: Status (extraction) and
    Conversion columns, needs-review badge, Sources-style pager.
  - 7B2b-4 @ 06d315c — per-row text preview (GET /documents/{id}/markdown
    as text, <pre> textContent, read once); Reprocess for owner / admin /
    researcher / editor via window.confirm + POST; list re-read after
    success; a 403 keeps the button.
  - 7B2c-1 @ 757128d (docs) — sample glossary: "Source detail" heading +
    18 sample rows, 26 KNOWN words.
  - 7B2c-2 @ a9839dd — i18n-coverage.js skips [data-debt-hidden] (D6);
    6 sample debt items hidden; 5 identifiers wrapped; empty-state
    heading "Source detail"; screen-detail added to the CI --require.
- Step 7C — Processing, COMPLETE @ 6474e60:
  - 7C-1 @ 522c7f3 — GET /documents/{id}/processing.
  - 7C-2 @ b13d7cc — sync_jobs.document_id column + backfill with EXISTS
    guard + org-match. Migration 0047.
  - fix 0047 @ f32a80a — WHERE job_type::text = 'document_ingestion'
    because 0014 adds the enum value in the same transaction and
    PostgreSQL raises UnsafeNewEnumValueUsage.
  - 7C-3 @ b6d98f4 — sync_job_stages table + SyncJobStageKey /
    SyncJobStageState enums + organization_id (Decision A). Migration 0048.
  - 7C-4 @ 16bb9d1 — emit stage events from ingestion behind
    AIOL_EMIT_STAGE_EVENTS (default false).
    D15: retroactive upload/security for initial uploads only; default
    is_initial=False, so only documents.py passes True.
    D16: reset_run in claim; commit-before-pipeline makes active rows
    visible mid-run; fail_active in fail() shares the SyncJob-failure
    commit.
    D17: FAILED/UNSUPPORTED -> conversion=failed + structure/ocr=
    NOT_TRACKED with detail "not run (conversion failed)"; EMPTY ->
    conversion=failed "no usable text" + structure/ocr=done.
    D18: reclaim_stalled broken; debt row V5-processing-stale-sweeper.
    D19: URL jobs out of scope; debt row
    V5-processing-url-jobs-stage-tracking.
    R2: redundant CI flag-on step removed. R3: pluralized "1 table" /
    "N tables", "1 OCR block" / "N OCR blocks".
    7 tests: flag-off guard, happy path, crashed run,
    FAILED+UNSUPPORTED, EMPTY, retry, flag turned off after upload.
  - 7C-5 @ 62768d7 — extend GET /documents/{id}/processing with
    job: JobRead | None (id, status, attempts, created_at, started_at,
    completed_at) and merge stage-events.
    D20: URL jobs (document_id NULL) and no-job docs -> job=None.
    D21: latest SyncJob by created_at DESC; semantics = "latest
    attempt".
    D22: format_count(n, singular, plural) extracted from
    stage_events._count, imported by processing_service ("1 table" /
    "N tables", "1 OCR block" / "N OCR blocks").
    D26: upload/security rows win when present (Section 4 was right);
    reprocess/URL naturally derived.
    11 tests (T-A..T-H, T-J, T-K + pluralization); stash proof: 11 fail
    pre-fix. No migration.
  - Test suite: test_7c_end_to_end.py @ 1191934 — scenarios A-J cover
    real flows (upload, reprocess, URL, cross-org, idempotency).
    10 tests, all pass. Validates 7C-1..7C-5 end-to-end.
  - 7C-6a @ c10fd28 (docs) — Processing screen glossary, 34 rows,
    36 KNOWN words.
  - 7C-6b @ 27b8ed7 — ProcessingRead gains document_title and mime_type
    from the already-loaded Document (no extra query).
  - 7C-6a2 @ 128f465 (docs) — 6 sample rows; screen renamed "Document
    processing" because the FA key "Processing" is the status.
  - 7C-6c @ 6474e60 — frontend for #screen-processing: live processing
    screen, entry point link from Source detail, full FA dictionary,
    mock alignment, Playwright test, --require gate. Note: found and
    fixed an infinite mutation loop caused by an identity FA mapping
    ("OCR": "OCR").
- Step 7D (Provenance):
  - 7D-1 @ 5caa754 — backend GET /knowledge/{id}/provenance
    (ProvenanceRead): one page of claims (limit/offset) with their
    claim_evidence links, plus evidence/sources/documents maps keyed by
    id (Rule 17: at most 6 queries, constant in claims/links). Claim
    carries predicate, object_value, joined text, status,
    evidence_strength; links carry link_id. Evidence has basis and
    subject_tested; documents have converter_version from the current
    conversion. total_claims = all claims; total_evidence = distinct
    evidence in this page. 4 tests (query count, happy path,
    pagination, cross-org 404). No migration.
  - 7D-2 @ 2d9d56c — live #screen-provenance?id= (kind 'provenance',
    provenanceScreen()): one call with limit=200 and a "Claims shown:
    N of total" line; each claim a .trail--fan card; remove link via
    confirm + DELETE /claim-evidence/{link_id} + reload, editor roles
    only, 403 keeps the button. EDIT_ROLES lifted to module scope;
    /auth/me read once per connection (connectionRole()), shared with
    Source detail. 62 FA entries + glossary section, 67 KNOWN words,
    allowlist pair 13/31 (both numbers). e2e/provenance.js (23
    checks); --require adds screen-provenance.
- 7E @ 9691372 — live #screen-add (kind 'add', addSourceScreen()):
  source picker from GET /sources/overview?limit=100 (read when the
  screen is shown, not on every connect); Document card -> POST
  /documents/upload (multipart, api() opts.form); Web page card -> POST
  /documents/ingest-url; success opens #screen-detail?id=<picked
  source> (neither reply carries a source id). Mock: Dataset and Site
  article cards removed; Research and Supplier document hidden
  (data-debt-hidden, no FA rows, per D6). Old #live-add-source panel
  (POST /sources) kept. 18 FA entries + glossary section, 9 KNOWN
  words. e2e/add-source.js (19 checks); --require adds screen-add.
- Step 8 (partial: 8A, 8C, 8D; 8B Knowledge detail skipped for now):
  - 8A backend @ 913c790 — KnowledgeGapRead.knowledge_object_name
    (model property; the gap list loads the object in one joined
    query, no N+1). 2 tests: name on every gap read; no per-row
    knowledge_objects lookup (fails without the join).
  - 8A/8C/8D frontend @ 75e09ef — live #screen-gap (kind 'gap',
    gapScreen()): ?id= -> GET /knowledge-gaps/{id} + GET
    /knowledge/{object}/gaps (2 calls, other open gaps as links); no
    id -> GET /knowledge-gaps?status=open (1 call, object names). It
    replaces the generic gaps table (its status filter is gone).
    "What has already been checked" hidden (V5-gap-history). Matrix
    and Coverage get data-live-wired; their 22 static strings
    translated (47 FA entries in all with the gap screen; 63 KNOWN
    words). V5-matrix-coverage-runtime-fa OPEN. e2e/gap.js (19) +
    e2e/matrix-coverage.js (13) = 32 checks; --require adds
    screen-matrix,screen-coverage.
  - 8B-1 @ 7c97cbb — GET /knowledge/overview?id= (alias of
    knowledge_object_id): one row with its counts, any status (archived
    and finished included), other filters ignored; unknown or
    cross-org id -> 404. 3 tests.
  - 8B-2 @ 1b603f3 — #screen-knowledge-detail?id= (kind
    'knowledgeDetail', knowledgeDetailScreen()): overview?id= +
    /knowledge/{id}/claims?limit=200 in parallel (2 calls); header,
    status badge, Trace a statement -> #screen-provenance?id=, 4 stat
    cards, claims with status and strength. The 4 sample pages became
    one (taranjebin renamed; saffron/garlic/thyme deleted; 17 links,
    the picker and FIXTURE repointed). AI visibility and Evidence by
    kind hidden (V5-knowledge-detail-visibility,
    V5-knowledge-detail-evidence-kind). Fixes: live CSS now hides the
    sample breadcrumbs/header on #screen-gap (8A bug) and
    #screen-knowledge-detail; i18n-coverage.js skips nested
    [data-debt-hidden] elements whole. 11 FA entries, 5 KNOWN words.
    e2e/knowledge-detail.js (21); gap.js tightened; --require adds
    screen-knowledge-detail.
  - 8B-3 @ 41f187d — Knowledge list names (table and cards) link to
    #screen-knowledge-detail?id=; the post-create "Open" goes there too.
    The inline panel stays, opened only by the Research workspace
    button (openDetail(it), no toWorkspace flag). build.js now builds
    one screen-knowledge-detail (first object, the two cards hidden)
    and its links point there; it was syntax-checked, not run (running
    it would overwrite the hand-edited index.html). knowledge-list.js
    108 checks (+2), knowledge-quickfix.js opens the workspace by its
    button. Step 8 is 100% complete.
- Step 9 (AI), partial:
  - 9A backend @ 21be62a — GET /ai-executions returns AIExecutionPage
    with counts_by_status (every AIExecutionStatus, 0 if none; one
    grouped query; ignores the status filter, keeps provider/model/
    parent filters). 1 test in test_phase17_ai_execution.py.
  - 9A frontend @ 4441fd5 — #screen-ai-executions (own module, own
    #aix-connect form, not in SCREENS): 1 request per load instead of 7;
    every runtime string through AIOL_I18N.set (status labels, cost,
    tokens, duration, page line, detail labels, state messages); status
    options show labels (still English in Persian: KEEP_LATIN skips
    select); intro rewritten as one sentence (the Persian layer
    translates per text node). 40 FA entries, 43 KNOWN words. Debt rows
    V5-ai-prompts, V5-ai-center-deletes. e2e/ai-executions.js (19);
    --require adds screen-ai-executions. An error hides #aix-body; the
    way back is Connect.
  - 9B @ b8c8724 — #screen-memory (own module, connects on aiol:live):
    no backend change (search = 1 call with full rows; versions and
    compare = 1 call each, on demand). data-live-wired; every runtime
    string through AIOL_I18N.set (headers, kind/change labels, totals,
    versions heading, compare result, pager, messages incl. a 403
    export message); JSON/JSONL/CSV/ZIP as identifiers. 51 FA entries,
    46 KNOWN words. e2e/memory-center.js (16); --require adds
    screen-memory.
  - 9C @ d4af282 — #screen-chat-settings (own module, aiol:live): no
    backend change (GET/PUT /chat/settings, admin only; 3 fixed calls:
    settings, routing policies, topics). data-live-wired; message and
    state lines through AIOL_I18N.set (state = on / saved-but-off /
    never-configured + no-resource warning); server errors in {error};
    topic names as <bdi>. 32 FA entries, 60 KNOWN words.
    e2e/chat-settings.js (15: one PUT with the form body, 422 message,
    Persian); --require adds screen-chat-settings.
  - 9D @ 4d4bd81 — #screen-ai-catalog (catalog block of the shared
    Catalog/Memory/Background/Agent script): no backend change (GET
    /ai-center/discovery = 1 call, server-side filters). data-live-wired
    on the section and data-live-keep on #cat-body (outside the panel,
    so live CSS would hide it). Type/status badges reuse the filter
    options' labels; total, empty, pager, connected note, import result
    and errors through AIOL_I18N.set. 37 FA entries, 40 KNOWN words.
    e2e/ai-catalog.js (14); --require adds screen-ai-catalog. There is
    no Agent Network screen: its agents list is inside AI Center (9E);
    memory profiles and background policies sit on another screen
    (index.html ~6245/6265). AI Center also loads discovery (limit=25)
    on connect, a duplicate of the catalog's read — a 9E item.
  - 9E @ e7f245f — #screen-ai-center: no backend change (resources = 3
    parallel calls, routing = 2; details on demand). data-live-wired
    on the section and data-live-keep on #aic-body (it was hidden in
    live mode — caught by a click test). No card hidden: every card has
    a working backend. All 180 static strings translated (intro split
    from its <code>, PostgreSQL as identifier, hint split into spans).
    Runtime text of Providers & accounts, Models and Routing through
    AIOL_I18N.set or translatable nodes: row() wraps strings in <bdi>
    (never translated), so UI words there are now ui() spans (Unknown,
    None, Not set, (disabled), (no adapter), empty-list messages);
    mode badge/select use the Create form's option labels; templates
    for "{model} on account {account}", "Set ••••{last4}", Testing,
    Edit limits, limits error, Connected to, Could not load; 18 error
    paths through failed() -> '{error}'. 210 FA entries, 172 KNOWN
    words. Debt V5-ai-center-runtime-fa: composites in the job panel,
    package verdicts, discovery rows, step aria-labels and the agent
    console script stay English. The duplicate discovery read on
    connect is still there. e2e/ai-center.js (17); --require adds
    screen-ai-center.
  - 9F @ 192c302 — #screen-chat (Command workspace) wired to the
    backend; Rule 17 already satisfied by the backend. Core runtime
    text (command list, editor header, save line, resume banner, plan
    basics, versions, messages) through AIOL_I18N.set. 93 FA entries.
    Debt V5-command-workspace-runtime-fa: the deep result renderers
    (synthesis plan line, budget/filter/cost/coverage lines, audit
    findings, per-result lists, publication message) still build
    English by concatenation. e2e/command-workspace.js (18); --require
    adds screen-chat.
- Step 10 @ 79a19fb — Visibility: no backend change. #screen-visibility =
  GET /visibility/summary + GET /telemetry/agents (2 parallel calls):
  per-signal counts (no score), caveats as sent, agents with type,
  confidence and count. #screen-visibility-detail = GET
  /visibility/observations (1 call); a row opens its question, answer
  and signals from the loaded list (no further request). #screen-access
  = GET /telemetry/access-policies + GET /telemetry/agents (2 calls):
  rules in specificity order, agents with stated purpose. All three are
  compact panels with a data-live-keep body; platform, agent and vendor
  names are .identifier. 129 FA entries, 154 KNOWN words. Debt rows,
  all OPEN: V5-visibility-platform-breakdown (per-platform table needs
  N summary calls), V5-visibility-detail-aggregates (live strip, stats,
  chart, map, breakdown, tabs, exports: no aggregate endpoint),
  V5-access-agent-decision (Access column + warning: one
  /access-decision per agent), V5-access-policy-edit (no rule editor).
  e2e/visibility.js (25); --require adds screen-visibility,
  screen-visibility-detail, screen-access.
- Rebrand @ e3709ce — "AI Core" -> "AI Core" in all text (99 files:
  harness, glossary, e2e, docs, backend docstrings, WordPress plugin and
  its .po/.pot). Folder cloud-core/, imports, CLOUD_CORE_* and
  http://core.test untouched.
- Step 11 @ e0da56f — Commerce = #screen-products only: GET /products
  (one call, server-side status filter and pages); a product opens from
  the loaded row and reads its offers (one call). 35 FA entries.
  e2e/commerce.js (16); --require adds screen-products. Debt rows, all
  OPEN: V5-products-offer-summary, V5-products-search,
  V5-products-create-ui, V5-commerce-payments-scope (payment,
  transactions and the 3 sample product pages stay sample-only).
- 9E-2 @ ca0ec2d (backend) + 196c733 (frontend) — DELETE /ai-center/
  providers|accounts|models/{id}, admin only, 409 with a count while
  dependencies exist (provider: accounts/models; account: routing steps
  or an active forced job; model: a routing policy naming it); the
  existing DELETE /accounts/{id}/credential stays 200 + account (user
  approved; no credential_version column). Errors use the
  {"error": {"message"}} envelope. Delete / Revoke credential text
  buttons for owner/admin only; AI Center reads the shared connection
  role (window.AIOL_CONNECTION_ROLE, one /auth/me per connection). Job
  panel, live progress, export, package counts and verdicts, discovery
  rows and pager, Walrus line, import result, step names
  (aria-labelledby), Agent Network list, session inspector and the
  orchestration console all through AIOL_I18N.set; 86 FA entries.
  V5-ai-center-runtime-fa and V5-ai-center-deletes CLOSED.
  test_ai_center.py 40 passed; e2e/ai-center.js 34.
- Native Apps & Device Intelligence @ 6965956 — branch
  claude/nice-fermi-du1d71 (f6cd926) merged --no-ff: apps/ (Tauri 2
  client suite for Windows, macOS, Android, iOS; apps/shared is the
  source), Device Intelligence (ADR-138, #screen-device-intel,
  e2e/device-intelligence.js), native-session auth routes (ADR-137),
  sign-in consent (ADR-139), signed desktop updates (ADR-140),
  migrations 0049-0051 (fresh-DB upgrade/downgrade/upgrade verified).
  5 conflicts resolved keeping both sides: index.html, ci.yml,
  i18n-glossary.md, check-persian.js, DEBT_REGISTER.md (CLIENT-* rows
  added). Duplicate FA keys removed (Accounts identical; Platform keeps
  the Step 10 translation). "Cloud Core" -> "AI Core" in the 71 merged
  files that still had it. 23 browser suites (578 checks) green
  locally; full backend suite left to CI (Rule 21). The client suite
  has its own workflow (.github/workflows/clients.yml).
- 12A @ a520f3e — auth screens, frontend only (user approved): #screen-login
  calls POST /auth/login-code/request and /verify when AI Core is
  connected or named by <html data-core-url>; otherwise the sample
  fixture (123456). Messages are the page's own, by HTTP status (401;
  423 with Retry-After 3600/86400 -> 1 h / 24 h; 429 cooldown -> the code
  step; 503). Success calls AIOL_LIVE_CONNECT with the token. Lockout
  text checked against login_code_service (5 min code, 3 wrong -> 1 h,
  3 more -> 24 h): unchanged. Hidden as debt: both Google buttons and
  dividers (existing row CLIENT-oidc), sign-up website field and
  marketing opt-in. New rows, all OPEN: V5-signup-website-field,
  V5-signup-marketing-optin, V5-signup-terms-record (checkbox is a
  client-side gate only). 68 FA entries; brand name and avatar initials
  marked .identifier.identifier--plain. e2e/auth.js (18).
- 12B @ 622d417 — website screens (blog, sections, subscribers; already
  live via the ADR-118 script) translated: messages, headers, labels,
  buttons through AIOL_I18N.set, dates via {d}, controls named by hidden
  translated labels (aria-labelledby). 54 FA entries. e2e/website.js (15).
- Gotchas found in 12: (1) i18n-coverage.js removes a [data-debt-hidden]
  element by its closing tag, so never put the attribute on a void
  element (<input>): wrap it in a <div>. (2) The Persian layer
  translates each text node, but the coverage tool joins text around a
  removed <bdi>/.identifier: add a fragment key too (fixed Step 10's
  User-Agent sentence; check in e2e/visibility.js). (3) .auth-check has
  display:flex !important, which beats [data-debt-hidden]: wrap it.
- 13A @ 3c3c5af — Settings live view: kind 'settings' (no longer the
  generic 'org' table); the nine Settings blocks carry data-live-keep
  (data-live-wired had hidden the live Preferences, Shared memory and
  Background cards); Appearance shows the saved theme and language.
  V5-topbar-lang-save-bug CLOSED: #topbar-lang sets #pick-lang and fires
  change, like the theme button.
- 13B @ 48e7073 — Account card (name, email, role) and a new Organization
  card from one GET /auth/me per connection (connectionMe; connectionRole
  uses it); owners/admins rename via PATCH /organizations/me (org() and
  the generic panel removed). Log out and Reset are client-side (token in
  memory only; Reset clears localStorage and the pickers without
  saving). 19 FA entries. Debt rows, all OPEN: V5-settings-self-profile,
  V5-settings-billing-card, V5-settings-factory-reset,
  V5-settings-font-picker, V5-settings-reset-backend.
- 13C @ 889db79 — Settings translated: 113 FA entries (all static text,
  the Research engine card's included; icon-split sentences get
  fragment keys; placeholders become Persian examples) plus the runtime
  text of Preferences, Shared memory and Background processing.
  e2e/settings.js (14). Debt rows, OPEN: V5-settings-research-runtime-fa
  (rq-* script, ~120 runtime strings), V5-research-sources-n-plus-one
  (up to 30 GET /research/sources/{id}/detail after a search).
- 14B @ 0fe44e1 — platform admin API and auth (user approved schema +
  auth): migration 0052 platform_admins (user_id unique, created_at, and
  the user's organization_id with a composite FK to users — the
  integrity test requires organization_id on every table; it does not
  limit what the admin reads). require_platform_admin reads the grant
  from the database on every request (no token claim). GET /auth/me adds
  is_platform_admin. /api/v1/admin: GET /overview (organizations total and
  active; users total and active = distinct audit-log actors in 30 days;
  failed sync jobs and AI jobs completed_with_failures in 24 h),
  /organizations (paged, search, user counts from one grouped subquery),
  /users (paged, search across name, email, organization; status
  filter), /users/{id}; sorting via apply_sort. Read-only; tenant routes
  unchanged. test_platform_admin.py (5); admin.py 100% covered. Fresh-DB
  migration upgrade/downgrade/upgrade verified.
- 14A/14C @ 26e1829 — admin screens live: Users reads GET /users for an
  organization admin, /admin/users (with organization column and
  server-side search) for a platform admin; the five sample user pages
  collapsed into #screen-admin-user-detail?id= (name, email, organization
  for platform admins, role, status, joined); #screen-admin-overview and
  new #screen-admin-orgs for platform admins only (nav hidden otherwise;
  non-admins are told so and nothing is requested). Debt rows, all OPEN:
  V5-admin-billing, V5-admin-trash, V5-admin-user-actions, V5-admin-grant.
  71 FA entries; e2e/admin.js (20). Step 14 is complete.
- Polish phase 1 (debt) @ bacec45 — GET /research/sources/summaries?ids=
  (up to 50, org-scoped, one call; the Research card uses it: Rule 17);
  POST /admin/grant (user_id or email) and DELETE /admin/grant/{user_id}
  (platform admin only, audit-logged, idempotent, 409 on self-revoke) with
  Grant admin / Make admin / Revoke on #screen-admin-users; every runtime
  string of the Research engine card is a template (130 FA entries; the
  evidence-graph edge lines inside bdi stay as sent). Rows
  V5-research-sources-n-plus-one, V5-admin-grant,
  V5-settings-research-runtime-fa CLOSED. New e2e/research.js (7) in CI;
  e2e/admin.js now 23.
- Polish phase 2 (design) @ 1e1c69a (+ f8599a7 restores index.html's
  mixed line endings after a sed edit) — one scoped style block for
  #screen-dashboard, #screen-sources, #screen-knowledge: larger stat
  figures, card lift on hover, tinted needs-review card, divided
  label/figure rows in the dashboard panels (.dash-panels replaces an
  inline grid style), framed tables, source icon tiles, framed knowledge
  toolbar. Tokens and logical properties only; no letter-spacing on
  Persian; reduced-motion respected. No logic or ID changes.
- Polish phase 3 (apps) @ b9c9e9b — Windows fixes in apps/shared:
  export-platforms keys '/'-joined (export --check had flagged all 194
  files), the design-sync test uses fileURLToPath, e2e/run.mjs honours
  PW_EXE. Unit tests 41/41 (were 38/41 on Windows). Shared-UI e2e against
  a local AI Core 24/26: the two misses come from the local venv's
  FastAPI 0.115.0 (requirements pin 0.136.3) closing the DB session before
  the chat stream body runs; CI installs the pin. No cargo locally.
- Polish phase 4 (real keys) @ 745a087 — visual-harness/e2e/real-keys.js
  (AI Center provider/account/credential through the forms + Test
  connection PASS; model + routing policy; a synthesis command Planned
  and Run on #screen-chat; the succeeded execution on
  #screen-ai-executions; the credential revoked at the end) and
  docs/e2e-real-keys.md. Not in CI; never run automatically. AI Center
  accounts have an Anthropic adapter only.
- Release phase 1 (design) @ 3bfcfb3 — the scoped style block extended to
  #screen-settings, #screen-admin-overview, #screen-admin-users,
  #screen-ai-center, #screen-ai-executions, #screen-memory: single gap under
  the intro note, card shadows and section-sized titles, Settings divided
  rows, Dashboard-style stat grids, framed tables, AI Center sub-forms in a
  band. CSS only; EN/FA x light/dark x desktop/390px checked.
- Release phase 2 (apps) @ 7ddb7ac — @tauri-apps/cli 2.12.2 -> 2.12.4 in all
  five app folders (lockfile from registry metadata; npm ci verified). Rust
  crates not refreshed (no toolchain here): V5-apps-cargo-update OPEN.
- Release phase 3 (deploy) @ 9953211 — docker-compose.yml: postgres
  (pgvector), redis, migrate (one-shot alembic), cloud-core (was api),
  celery-worker (was worker), celery-beat, visual-harness (nginx :8080);
  Postgres/Redis on 127.0.0.1; .env optional. Root .env.example documents
  every setting (optional ones commented: empty values are read as "" and
  an empty boolean refuses to start). CI job "Deployment stack (docker
  compose)" builds and boots the stack. Runners stay ubuntu-24.04 (=
  ubuntu-latest; 26.04 is the beta-tier image). development.md uses
  `exec cloud-core`.
- Release phase 4 (real-key script) @ afb9d8d — scripts/start-real-e2e.ps1
  (checks ANTHROPIC_API_KEY, AI_CREDENTIAL_KEY, AIOL_TOKEN, AIOL_TOPIC_ID;
  compose up postgres/redis/celery-worker; local backend on 8010; runs
  real-keys.js; always stops the backend). Compose passes APP_ENV and
  AI_CREDENTIAL_KEY through from the shell. Never run with real keys here.
- Local env: cloud-core/.venv updated to the pins (FastAPI 0.136.3,
  Starlette 1.8.0) from the Tsinghua mirror (files.pythonhosted.org does not
  resolve here); chat streaming fixed locally.
- Debt priority 1 @ d4fab6e — PATCH /users/me (name, email; lower-cased,
  unique, audit-logged) + the Edit profile panel on Settings (the old
  verification sample stays out); GET /products?search= (name or SKU) + the
  live Search field; Reset all settings PUTs the defaults first (an empty
  notifications and a null font now clear what was stored). Rows
  V5-settings-self-profile, V5-products-search, V5-settings-reset-backend
  CLOSED; new V5-self-email-verification OPEN.
- b5fdcf7 — apps/shared e2e waits for the background device registration
  (polling, 30 s) instead of fixed sleeps: 50/50 locally (was 38/41).
- Debt priority 2:
  - 27b166b New product form on #screen-products (POST /products; new
    products start as Draft). V5-products-create-ui CLOSED.
  - 7ab8606 AI access rules: Change (PUT with the rule's own subject and
    purpose) and Delete, owner/admin only. V5-access-policy-edit CLOSED;
    new V5-access-policy-create OPEN.
  - 5eab4ab GET /visibility/aggregates?days= (counts only; unknown actors
    and missing countries reported, not folded in); d3d8e37 the report's
    four stats and per-day chart with range tabs. V5-visibility-detail-
    aggregates stays OPEN (live strip, map + country table, breakdown,
    exports pending).
- Pre-release fixes:
  - ee50657 confirmed sign-in email change (V5-self-email-verification
    CLOSED): PATCH /users/me refuses `email`; POST
    /users/me/email-change-request mails a 6-digit code to the new address
    (hashed, 5-minute life, cooldown, 5 an hour, 409/422/429/503) and POST
    /users/me/email-change-verify applies it (3 wrong codes void it, 409 on
    a race, audit-logged, the old address told). Table
    email_change_requests, migration 0053. Settings: read-only email +
    Change email two-step form.
  - 19e5fc4 test_phase13_telemetry.py: six date.today() calls became the
    UTC date, so the content-stats tests no longer fail between 00:00
    local and 00:00 UTC.
- Phase A (final polish: 5 debts; the user authorised running it
  autonomously, pushing without waiting for CI, and the schema + auth
  changes of the last two):
  - 9500bcd New rule on #screen-access (owner/admin): the rule editor with
    Applies to (an actor type or an agent seen) and Purpose (Any or an
    AccessPurpose: training, search_indexing, answering, agent_action,
    preview, unknown); Free/Paid/Forbidden (no Not configured); a subject +
    purpose that already has a rule is refused before the PUT (it would
    overwrite that rule). V5-access-policy-create CLOSED. visibility.js 45.
  - f43c7a9 Top countries / Actor types / Top pages cards on the live report,
    from the same /visibility/aggregates reply (fields by_country,
    by_actor_type, top_pages); first 10 rows each; country names from
    Intl.DisplayNames through a new {region} argument in the i18n core;
    three in a row, stacked below 960px. V5-visibility-detail-aggregates
    stays OPEN (map, Queries breakdown, live strip, exports).
    visibility.js 50.
  - fe7f65a font picker on Settings: System default (null = IBM Plex Sans +
    Vazirmatn), Vazirmatn, Noto Sans Arabic (added to the Google Fonts
    link); applied through <html data-font>; IRANSans not offered (a
    commercial face the page never loads). V5-settings-font-picker CLOSED.
    settings.js 40.
  - f3f8f5a sign-up website: SignupRequest (it lives in api/v1/auth.py)
    .website, an http(s) address with a dotted host or 422;
    signup_codes.website -> organizations.website when the code is
    verified; migration 0054. V5-signup-website-field CLOSED.
  - f26fe15 sign-up opt-in: SignupRequest.marketing_optin (default false);
    signup_codes.marketing_optin -> users.marketing_optin_at (dated at the
    request; null = no consent); migration 0055. Stored only: nothing sends
    updates and Settings cannot withdraw it. V5-signup-marketing-optin
    CLOSED. auth.js 24.
  - Local runs: the global playwright-core (1.64 alpha) wants chromium
    build 1247, which is not installed; the browser suites run with PW_EXE
    = %LOCALAPPDATA%\ms-playwright\chromium_headless_shell-1194\chrome-win\headless_shell.exe.
    Backend tests for 0054/0055 ran on a throwaway database (dropped
    afterwards); the dev database `aiol` stays at 0053 until `alembic
    upgrade head` (the compose migrate service runs it).
- Phase B (debt, no schema change; user-authorised to run autonomously and
  push without waiting for CI):
  - 3b2a2c1 GET /products rows (ProductListRead) carry offer_count and
    best_availability (in_stock > preorder > backorder > out_of_stock >
    discontinued; null = no offer) from a grouped offers subquery joined into
    the page query. Offers + Availability columns back, sample and live;
    pre-order now shares the warning badge. V5-products-offer-summary CLOSED.
  - 25dfc02 GET /telemetry/agents rows (AiAgentListRead) carry `decision`
    (the tier for the agent's declared purpose) and the page (AiAgentPage)
    agents_without_decision over every agent. Rules read once and resolved
    in memory with evaluate()'s four levels (tiers_for_agents; a test
    compares it with evaluate() on every level). No rule = unset (Not
    configured), not free (ADR-077; the user's brief said free, the service
    and the warning need unset). Access column + warning on #screen-access.
    V5-access-agent-decision CLOSED.
  - 7829c9b GET /visibility/summary carries by_platform (platform,
    observations, last_observed_at) from the rows it already reads, so
    #screen-visibility stays at two calls (the brief said aggregates; the
    screen reads the summary). No request count per platform: page views
    have no platform. V5-visibility-platform-breakdown CLOSED.
- Phase B-3 (debts with no schema change; autonomous, pushed without
  waiting for CI). 9 commits, 13 rows CLOSED:
  - b48df8a V5-users-view-aria-label (Users toggle group named Display mode).
  - 44796d1 V5-aiagent-model-drift: AiAgent and five more composite-FK
    targets (documents, products, queries, sites, visibility_projects)
    declare uq_<table>_id_organization_id (names from their migrations; no
    migration). test_models_create_all.py builds every table with
    create_all() on a new empty database.
  - 997e43a V5-migration-fresh-db-local-check:
    scripts/check-migrations-fresh.ps1 (throwaway database in
    aiol_postgres; upgrade head, downgrade -1, upgrade head; -Full =
    downgrade base). The bash verify_migration_cycle.sh cycles whatever
    DATABASE_URL points at: never aim it at the dev database.
  - 43d959e V5-processing-stale-sweeper: documents.reclaim_stalled calls
    ingestion_job_service.reclaim_stalled() and runs from beat every
    INGESTION_RECLAIM_INTERVAL_SECONDS (300).
  - a664f8b V5-source-detail-tab-evidence / -claims / -knowledge: live tabs
    on Source detail (Documents first; each list read once per visit);
    GET /claims?source_id= and GET /knowledge?source_id= (EXISTS through
    claim_evidence).
  - 6f25ae4 V5-source-export: GET /sources/export.csv (list filters, up to
    10,000 rows, BOM, formula-safe cells) + Export CSV on Sources.
  - a82ea59 V5-source-detail-delete: DELETE /sources/{id} (owner/admin;
    409 with counts while evidence, publication citations or research
    dependencies use it; audit-logged) + Delete on Source detail.
  - b330404, 9343221 (docs): P12-budget-race, P3-original-retention,
    P3-async-ingest and MARKITDOWN were already done (stale rows; checked
    against code and passing tests).
  - Gotcha: i18n-coverage.js reads the first string literal inside
    AIOL_I18N.set(...) as the template, so never nest el('x', 'class') in
    the call; create the node first.
  - Gotcha: a sample <a href="#screen-..."> is followed by the router even
    with preventDefault; an action in sample mode must be a <button>.
- Theme toggle: V5-theme-toggle-ui CLOSED @ fdc7cd7 (toolbar toggle
  repaired, WAI-ARIA toggle-button pattern, e2e/theme-toggle.js).
- Debt state: V5-topbar-lang-save-bug OPEN (#topbar-lang never fires
  change on #pick-lang). V5-source-detail-empty-a11y-name CLOSED
  (Step 7B2c-2). 7B source-detail debt: 11 rows from 7B2b-1 plus
  V5-source-detail-more-actions from 7B2c-2, all OPEN.
- Debt row V5-migration-fresh-db-local-check added @ f32a80a.
- CI now runs i18n-coverage.js --require
  screen-knowledge,screen-sources,screen-detail,screen-processing,screen-provenance,screen-add,screen-matrix,screen-coverage,screen-knowledge-detail,screen-ai-executions,screen-memory,screen-chat-settings,screen-ai-catalog,screen-ai-center,screen-chat,screen-visibility,screen-visibility-detail,screen-access,screen-products,screen-device-intel,screen-login,screen-signup,screen-login-code,screen-site-blog,screen-site-sections,screen-site-subscribers,screen-settings,screen-admin-users,screen-admin-user-detail,screen-admin-overview,screen-admin-orgs
  and 28 browser suites (the last is research.js).
- Phase A (v32): 9500bcd, f43c7a9, fe7f65a, f3f8f5a, f26fe15 + v32 (65c86fe).
- Phase B (v33): 3b2a2c1, 25dfc02, 7829c9b + v33 (810e161).
- Phase B-4 (schema changes; the user approved exactly three migrations):
  - Task 1 @ 624aa78 — source archive (migration 0056: sources.archived_at,
    archive_reason); POST /sources/{id}/archive and /unarchive; include_archived
    on /sources, /sources/overview, export.csv. test_source_archive.py (5).
  - Task 2 @ d89f64b — evidence kind (migration 0057: evidence.kind enum);
    GET /knowledge/{id}/evidence-by-kind (one grouped query, counts only);
    new row V5-evidence-kind-autoclassify OPEN. test_evidence_kind.py (3).
  - Task 3 @ cfa93a7 — admin trash (migration 0058: users.deleted_at,
    deleted_by_id). DELETE /admin/users/{id} (409 self / last active owner),
    POST .../restore, DELETE .../purge (only from the trash); a deleted user
    cannot sign in (password, email code, token, session refresh);
    ?deleted_only / ?include_deleted. V5-admin-trash CLOSED,
    V5-admin-trash-sample OPEN. test_admin_trash.py (5), auth suites 155.
    Held for the security audit, committed after it found no Critical/High.
- Security audit run-1 (HEAD 624aa78, standard profile, source-only, 33 of
  35 agent runs; report ~/security-audit-skill/02-core-tool-full-repo/run-1/
  REPORT.md): no Critical, no High. Confirmed and logged @ 0f4012f:
  Medium [AUTH] SEC-login-code-lockout, Medium [AUTH] SEC-chat-memory-org-read,
  Low [AUTH] SEC-job-key-precreate, Low SEC-subscriber-csv-injection,
  Low SEC-memory-export-csv-injection. Knowledge chain: no route writes a
  cross-org reference that is later read (V5-tenant-isolation-composite-fk
  stays "no current bug").
- Architecture doc: docs/ARCHITECTURE.md @ 8d28ce9 (replaces the stub in
  place; Windows is case-insensitive), §3 tenancy correction @ 49b02af.
- Register correction @ aef4be6: A3 narrowed (migration 0010 only converted
  the products chain); V5-tenant-isolation-composite-fk added OPEN (the
  knowledge chain is on single-column FKs, checked against the live schema
  at 0058; organization enforced only in the query layer; no current bug).

## 5. In progress — next step

### 2026-11-21 — verified Git-history correction (supersedes old F statuses)

- F-1 read-privacy code: fe3eba8 (reapplied); 25 focused tests were
  reported passing in the earlier Codex session at 5fa8e4c. Additional
  reserved job-key safeguard 6829261 and security regression 4bf1b36
  are ancestors of the current integration branch.
- F-2 implemented: be691cf, "Complete phase F chat retention and audit
  archives"; service `chat_deletion_service.py`, scheduled retention
  worker, archives, migrations 0062–0068 and related tests exist in
  Git. 3a76d69 and 85d489c subsequently fixed backend CI/tests;
  migration 0069 addressed conversation upload tenancy.
- Backend and WordPress CI on PR #3 completed successfully at head
  554038a. That is integration CI evidence, not proof of an independent
  F-1/F-2 security audit or production migrations.
- Previously written 2026-11-19 F-2 "proposed/unimplemented" statements
  below are historical snapshots, NOT present-day implementation status.
  Preserve them as decision and design history.
- Remaining: confirm any task-specific regression and independent
  security audit/rollout evidence before marking these phases fully
  verified. Do not recreate already committed features.

### 2026-11-19 — F-1 local verification and F-2 decisions

- The owner's Codex CLI transcript reports 25 passed, 0 failed, 0 skipped
  on `5fa8e4cf592f5118c6a5aa5882c63407b24b072a`. The durable F-1
  read-privacy fix is committed in `fe3eba8`. See the Debt Register for
  exact test counts and the separate GitHub Actions failure.
- The current conversation DELETE endpoint checks ownership, records
  `chat.conversation_deleted`, deletes the conversation, and commits.
  The conversation FK cascades its research-request links. F-1 persists
  privacy on research/gap roots independently of those links. F-2 still
  needs a durable way to identify every derivative of a particular
  conversation for deletion and retries.
- Owner decisions recorded for F-2:
  1. When a conversation is deleted, keep generated knowledge for its
     owner in the database. Delete the other conversation data, including
     uploaded sources belonging to that conversation, subject to the
     separate rule for operational records below.
  2. Preserve generated knowledge selected as public or already published.
     Keep its publication state and normal visibility rules.
  3. Retain audit, execution, and accounting records indefinitely by default.
     If a senior administrator deletes such a record, retain it in the
     background for one year from that deletion, then permanently purge it.
  4. Calculate automatic retention from last activity. Cancel and remove
     in-flight work associated with the deleted conversation.
- Design details to confirm before rollout: treatment of private knowledge
  on account deletion, the senior administrator role and restore permissions,
  the fallback for conversations with no activity, and how to keep citations
  meaningful after deleting an uploaded source. Execution metadata retained
  under item 3 needs a defined boundary with private prompts and outputs
  covered by item 1.
- Proposed invariant for F-2: revoke access to deleted data at deletion, prevent queued
  or active workers from publishing late results, and make targeted
  cleanup safe to retry. Acceptance should cover repeat deletion, worker
  races, cleanup failure and retry, shared-data preservation, and tenant
  isolation. See the first implementation step below.

#### F-2 first delivery — conversation deletion

- Source review at `5fa8e4c`: the delete endpoint removes the conversation;
  chat attachments are stored as IDs on messages and the attachment list
  alone does not establish exclusive ownership of a file. Chat answer jobs
  use a message-derived job key, and research runs in an independent worker
  session with intermediate commits. The knowledge object has organization
  scope and public visibility, which do not establish private user ownership.
- Proposed implementation: record durable, tenant-scoped conversation
  provenance for exclusively owned uploads, jobs, and research artifacts.
  In the deletion transaction, revoke conversation access and persist a
  cleanup request before cascading message and research-request links.
  Guard writes from both the synchronous answer path and research worker
  using the same deletion state at the point of persistence. Cleanup must
  be retryable and must confirm ownership before removing any file or row.
- Acceptance: the owner retains completed knowledge in a user-scoped
  record; public/published knowledge and independently shared sources
  survive; verified exclusive uploads and transient artifacts are removed;
  an unverified historical attachment is not purged automatically; a late
  worker cannot restore content; cleanup can be replayed without collateral
  effects. When a retained assertion loses its sole source, indicate that
  the source is unavailable. Exercise these cases on disposable PostgreSQL.
- Working interpretation for this delivery: retain completed research
  results recorded as knowledge and outputs explicitly saved as knowledge.
  Ordinary chat answers are conversation data. Account deletion and
  retention sweeps are outside this first delivery.
- First implementation step: message persistence now locks and reloads
  the conversation row before appending a turn. An already deleted
  conversation returns 404 even when held in the session identity map.
  A focused regression covers that stale-session case. Python parsing
  and `git diff --check` passed. The PostgreSQL regression has not run
  because Docker Engine access was denied from this session.
- Research worker step: the chat research path now checks and locks the
  conversation at lifecycle writes, including after a provider returns
  and before saving the task outcome and references. If deletion wins,
  the worker stops without reporting a completed result. A regression
  simulates deletion during the provider call. Syntax and diff checks
  passed; the PostgreSQL test still awaits Docker access.
- Conversation DELETE now locks the owner-scoped conversation and
  cancels pending, queued and running tasks in its exclusively linked
  private research projects, in the same transaction as deletion.
  Projects must match the tenant and owner, and a link to another
  conversation excludes the project. The deletion audit records a
  cancellation count. The task executor also checks the persisted task
  state around provider execution so a cancelled task cannot publish
  its returned outcome through that executor. This does not interrupt
  an external request already sent to a provider.
- Migration `0062` adds durable conversation provenance and a deletion
  marker to AI jobs created by chat. Conversation DELETE cancels those jobs
  and removes their prompts, item failure details, and working memory in
  the same transaction. Completed job statuses and execution/accounting
  rows are retained. The worker refuses a new lease or late result writes
  after deletion, and AI Center control cannot restart a deleted job.
  Migration backfills historical jobs only when the persisted user turn,
  assistant turn, execution, exact job key, owner and tenant agree.
  Historical jobs without that evidence remain outside bulk cleanup.
  The guarded migration test now checks both a valid historical link
  and a mismatched-owner case through revision `0062`.
- Cancelled research tasks also have their transient query and result
  cleared. Independently linked projects, published knowledge, and shared
  sources are outside these deletes.
- Migration `0063` adds independent, owner-scoped snapshots of eligible
  completed answers. `POST /chat/messages/{id}/save-knowledge` is
  idempotent and `GET /chat/saved-knowledge` lists the caller's snapshots.
  The origin message ID has no cascade, so deleting a conversation keeps
  its saved answer. Snapshots keep numbered citation metadata, omit
  bibliographic fields for user uploads, and identify deleted or archived
  source records as unavailable. A source record's availability is not
  proof that its full text is accessible. Snapshots are not published or
  included in organizational retrieval. The shared client offers Save as
  knowledge on eligible answers and a paginated Saved knowledge account
  menu. Windows, macOS, Android and iOS are generated from that client.
  A completed chat research request also saves its eligible re-answer
  when at least one citation still points to an active source in the
  same tenant. The snapshot and request completion commit together.
  No-result requests and raw discovery output create no saved knowledge.
  This behavior has regression coverage awaiting PostgreSQL execution.
- Migration `0064` and the chat API add a private upload path. File bytes
  are stored under the conversation with a cascading FK. Uploads are
  limited to 5 MiB each and 10 per conversation, and only its owner can
  upload, list or download. Clients offer this separately from the
  existing shared library upload. Private files are not indexed or read
  by the answer pipeline. A backend regression covers owner access,
  cross-tenant denial and cascading deletion.
- Migration `0065` records the originating chat request on new research
  tasks. Conversation deletion clears proven task queries and result
  payloads, redacts persisted discovery query text, and removes raw
  hits and task-reference links. Task status, provider run metadata,
  referenced sources and saved knowledge are retained. The deletion
  marker guards later edits and task state transitions. Existing tasks
  without explicit provenance are not retroactively scrubbed.
- Conversation deletion now also redacts the generated title and
  objective of exclusively linked private projects when the stored
  field exactly matches the value derived from the request. Edited
  fields and projects linked elsewhere are preserved. The deletion
  audit records a count without copying those fields. Older task audit
  events name the project and task type but omit the originating
  request ID, so ambiguous historical task payloads remain excluded.
- Existing library files and historical attachment UUIDs do not
  establish exclusive ownership and are excluded from this cleanup.
- Manual deletion and the retention worker now use one transactional
  deletion service. Automatic retention is off for an unset
  `retention_days`. Otherwise the clock uses the latest of conversation
  creation, update, message activity and private upload. The hourly
  Celery Beat task handles up to 100 conversations per pass, skips rows
  locked elsewhere, and rechecks activity and policy before deleting.
  Saved knowledge remains independent of the conversation. The audit
  distinguishes automatic deletion from an owner's explicit request.
  The regression covers the exact cutoff, batching, recent activity,
  disabled retention, and preservation of saved knowledge.
- On Windows, use `scripts/verify-chat-postgres.ps1` from host PowerShell
  with Docker Desktop running. It creates its own loopback-only pgvector
  and Redis containers, separate app and migration databases, and a
  temporary Python environment. It verifies both database identities,
  migrates the app database, and runs the five chat/privacy/migration
  test files. The Windows PowerShell 5.1 parser and denied-Docker
  preflight were checked from Work. The owner-provided Windows run verified
  both disposable database identities and migrated the app database to
  `0065`. Four suites passed (52 chat, 22 research, 14 privacy, 10 F-1
  gate). The migration-backfill suite failed before assertions because a
  synthetic assistant message omitted its required answer state. The
  test fixture was corrected. The owner reran the runner with
  `-MigrationOnly` against a fresh disposable database: 1 passed, exit 0.
  Across those runs, all 99 focused PostgreSQL tests passed.
  Docker access was confirmed from host PowerShell. The Work session's
  Docker named pipe still denied access.

### Historical snapshot (v37) — audit remediation before local F-1 verification

- Rule 22 (feature review questions) applies to every feature: answer the four questions before each
  commit (see §2).
- Done since v36 (all pushed):
  - 6c4ea90 SEC row line refs; 49b02af/aef4be6 tenancy FK doc + A3 correction (earlier).
  - SEC-login-code-lockout, option B: d6c5a20 (migration 0059), 11cbde0 backend, 2160dc9 harness,
    4226539 native + CI emailed-code e2e. "B implemented at 11cbde0; residual bounded DoS per SEC row."
    The row stays OPEN (partial) until the email sign-in link lands; then CLOSED with the criterion-2
    exception written in (GPU ~2 ms per request; Argon2id is the future improvement; criterion 3 passes).
  - cc1d1c7 Persian review records (docs/phase3-fa-review.md, docs/captcha-pow-fa-review.md).
  - 8e99e67 JSON-LD break-out fix (audit High, WordPress public pages); 78d2d11 CI job for the plugin
    tests; 0b90da1 & round-trip test.
  - d4e8970 archived (any non-ACTIVE) site disconnects its WordPress installation (Medium [AUTH]).
- Audited at 624aa78; fixes landed at 11cbde0 .. d4e8970 (and 8e99e67 for the plugin).
- Retroactive four-question answers for 8e99e67 and 78d2d11 are in the session report, not in commit
  bodies (pushed history not rewritten).
- SEC-chat-memory-org-read remains OPEN and Medium. F-1 code is present, using AIJob.stage plus
  created_by_user_id rather than job-key prefixes; linked research projects/tasks/gaps use their
  ConversationResearchRequest provenance. Tests were expanded in cloud-core/tests/test_chat_privacy.py
  but could not run: the project .venv is absent and system Python lacks pytest/SQLAlchemy. Maturity:
  CODE_PRESENT, TEST_CODE_EXISTS; not TESTED or RUNTIME_VERIFIED.
- Important F-2 boundary: conversation deletion cascades ConversationResearchRequest, so project/gap
  ownership links disappear while research projects/tasks and AIJobs/items/working memory remain.
  Research project/gap access may become organization-wide after deletion. Deletion policy is unchanged;
  F-2 is audit/design only and needs durable provenance and owner decisions.
- F-2 proposed boundary (not implemented): revoke access first, then perform an idempotent retryable
  cleanup of conversation-owned prompts, results, and memory; preserve or anonymize execution/audit
  facts only under an owner-approved legal/retention rule; cancel dispatched research where possible;
  decide separately whether canonical sources/evidence remain organization knowledge. Durable ownership
  provenance must survive request deletion. No chat retention sweep was found; define its age anchor,
  null semantics, legal holds, and treatment of in-flight work before implementing `retention_days`.
- This workspace is the restored clone at C:\Users\Hamed\Downloads\AI-Operating-Layer-RESTORED;
  current HEAD/anchor remains committed 2243583 while remediation is uncommitted.
- Next, in order:
  1. Finish F-1 verification when the project test environment is available; only then assess closure.
  2. Obtain owner decisions and implement/verify F-2 as a separately approved phase.
  3. Other existing debt and audit findings remain open as listed below.
- Audit areas still open as findings (not rows yet): uncapped query import (queries.py:82, Medium), URL
  fetch with no total deadline (url_source.py:216, Low/Medium), blank-page PDF OCR (local_pdf.py, Low,
  only with tesseract).

### Earlier notes

- Step 8 (Knowledge tools) is DONE (see §4).
- Step 9 (AI) is 100% complete: 9A-9F done (see §4).
- Step 9 is 100% complete including 9E-2 (see §4).
- Step 10 (Visibility) and Step 11 (Commerce) are complete (see §4).
- The native apps and Device Intelligence are merged (see §4).
- Step 12 (Website + Auth) is 100% complete: 12A + 12B (see §4).
- Step 13 (Settings) is 100% complete: 13A + 13B + 13C (see §4).
- Step 14 (Admin) is 100% complete: 14B + 14A/14C (see §4).
- ALL STEPS 5–14 ARE 100% COMPLETE — the visual-harness phase is finished.
- All Steps (5-14) and final polish (Debt, Design, Apps, E2E) are complete.
- All development, design, native apps, deployment, and testing phases are complete. The project is ready for production release.
- Debt priority 1 and priority 2 are 100% complete (see §4).
- All critical pre-release issues are resolved (v31): the sign-in email
  changes only after confirmation (V5-self-email-verification CLOSED) and
  the telemetry tests no longer depend on the local time zone.
- Phase A is complete (v32): V5-access-policy-create,
  V5-settings-font-picker, V5-signup-website-field and
  V5-signup-marketing-optin CLOSED; V5-visibility-detail-aggregates now has
  stats + chart + breakdowns, still OPEN for the map, the Queries
  breakdown, the live strip and the exports.
- Phase B is complete (v33): V5-products-offer-summary,
  V5-access-agent-decision and V5-visibility-platform-breakdown CLOSED.
- Remaining debt is non-blocking: V5-visibility-detail-aggregates
  (partial), V5-apps-cargo-update (Rust 1.99.1 installed 2026-11-02, but
  the MSVC Build Tools and Windows SDK are missing, so cargo cannot link
  yet), and the older OPEN rows.
- Before a release: run scripts/start-real-e2e.ps1 with real keys (never
  run yet), update cloud-core/.venv to the pins, and close or accept
  V5-apps-cargo-update (cargo update + Client suite CI). The .venv is
  updated (2026-11-01).
- Phase B-3 is complete (v34): 13 rows CLOSED (see §4); 54 rows OPEN.
  Left from B-3 on purpose: V5-matrix-coverage-runtime-fa and
  V5-command-workspace-runtime-fa (each ~50-100 new runtime strings, some
  built from server keys: do them as their own step with an English->FA
  table for owner review first), and V5-source-detail-tab-history (needs a
  decision on who may read audit logs) and -tab-artifacts (needs a
  source-level artifacts endpoint).
- Phase B-4 is in progress (v35): Tasks 1 and 2 committed, Task 3 held
  (see CURRENT above). Still to do: the two runtime-Persian steps above. Deferred: the real-key test (scripts/start-real-e2e.ps1) and
  Phase C, the Windows installer (blocked until the MSVC Build Tools and
  Windows SDK are installed: cargo cannot link without them). The real-key
  test is missing, on 2026-11-02: the four variables (ANTHROPIC_API_KEY, AI_CREDENTIAL_KEY,
  AIOL_TOKEN, AIOL_TOPIC_ID), and a topic: the dev database has no
  knowledge object or evidence yet. Still open: V5-admin-billing,
  V5-admin-trash, V5-admin-user-actions, V5-settings-billing-card,
  V5-settings-factory-reset, V5-signup-terms-record, CLIENT-oidc,
  V5-commerce-payments-scope,
  V5-command-workspace-runtime-fa and the duplicate discovery read on
  connect.
- Debt rows added in 9A: V5-ai-prompts OPEN; V5-ai-center-deletes CLOSED (9E-2).
- Debt rows added in 8B-2, both OPEN: V5-knowledge-detail-visibility,
  V5-knowledge-detail-evidence-kind. The detail's Trace a statement
  link is the first entry point into #screen-provenance?id=
  (V5-knowledge-provenance-link, still only in this file).
- Debt rows added in 8A/8C/8D, both OPEN: V5-gap-history,
  V5-matrix-coverage-runtime-fa.
- Debt rows added in 7E, all OPEN: V5-add-source-dataset,
  V5-add-source-site-article, V5-add-source-research,
  V5-add-source-supplier, V5-add-source-ui-merge (old "Add a source to
  AI Core" panel overlaps the Web page card and has no Persian).
- Debt: V5-knowledge-provenance-link OPEN — nothing links to
  #screen-provenance?id= yet (no entry point from Knowledge), although
  the no-id message says "Open one from Knowledge". Not yet written to
  DEBT_REGISTER.md.

## 6. Next action

For F-1/F-2 use the 2026-11-21 correction at the start of §5,
then older design notes only for history. Both have committed code;
only targeted verification or evidence-based gaps remain.

For other work, state in sync → ask the user which comes next: the SEC-* fixes (§5,
Medium [AUTH] first) or Phase B-5.

Case A — changed HEAD or branch: validate §3.1 ancestry and expected
handoff; SHA inequality alone is not a blocker.
Case B — unknown edits, missing commits, divergence: stop safely.
Case C — relevant CI failure: report as unverified and resolve before
claiming that task complete.

## 7. Open decisions (blocking)

(none currently)

## 8. Preferences

- Persian speaker; Windows PowerShell.
- User runs Claude Code CLI separately. You are planning/review only.
- Wants explicit "decision needed" lists over assumptions.
- Commits only after explicit approval.
- No "waiting for CI" filler — report progress only.
- Prefers ~30-line snippets over full diffs.
- Long test commands: append --durations=20 + PowerShell beep.
- GitHub API works without a token in this setup; user checks UI
  manually when needed.

## 9. Changelog

- v1 @ 97325af — created from a fresh chat. 7B1 in-progress captured.
- v2 @ 97325af — §0 rewritten: drift check offloaded to Claude Code.
  Fixed §1/§3/§5/§8 factual errors.
- v3 @ 97325af — drift-check mechanics: unify to ^docs rule; drift prompt
  asks for anchor directly; §0 step 3 compares ANCHOR not HEAD.
- v4 @ 8072ead — 7B1 and DEBT theme-toggle committed. §3/§4/§5 updated.
  §10 added: merged history from two prior sessions. §2 expanded from 10
  to 21 rules. Anchor now 8072ead.
- v4a @ 8072ead — fixes on top of v4 before its first commit:
  CI status, Reprocess roles (backend-authoritative), debt count 8→11
  (adds Artifacts/Evidence/Provenance tabs), hidden-tabs expanded to 6,
  §2 rule 12 reworded to match code. Anchor unchanged.
- v4b @ 8072ead — three consistency fixes before v5: debt count unified
  to 11, §6 prompt item 7 lists all 6 hidden tabs, Artifacts rationale
  corrected (backend exists; hidden for scope). Anchor unchanged.
- v5 @ a9839dd — session closed Step 7B (7B2a, 7B2b-1..4, 7B2c-1/2) and
  the V5-theme-toggle-ui repair; §3/§4/§5/§6 rewritten; Step 7C is next.
  CI on a9839dd was still running when this was written. Anchor now a9839dd.
- v6 @ b6d98f4 — 7C-1, 7C-2, fix 0047, 7C-3 committed. New lessons
  recorded in §10.2.
- v7 @ 16bb9d1 — 7C-4 shipped (flag-gated stage events, D15-D19).
  Two debt rows added. 7 tests. CI green.
- v8 @ 62768d7 — 7C-5 shipped (job object + merge, 11 tests).
  D20/D21/D22/D26 documented.
- v9 @ 1191934 — 7C end-to-end suite added. 7C-5 complete. Ready for
  7C-6.
- v10 @ 6474e60 — 7C-6c shipped. Step 7C is complete. v9's stale
  "in_progress" is corrected to green.
- v11 @ 2d9d56c — 7D-1 (5caa754) and 7D-2 (2d9d56c) shipped. Step 7D is
  complete; 7E (Add source) is next. Debt V5-knowledge-provenance-link
  noted.
- v12 @ 9691372 — 7E shipped (live Add source: upload + URL cards).
  Step 7E is complete; Step 8 is next. Five V5-add-source-* debt rows.
- v13 @ 75e09ef — 8A, 8C, 8D shipped (backend 913c790). Gap, Matrix and
  Coverage screens are now live. 8B remains.
- v14 @ 1b603f3 — 8B-1 (7c97cbb) and 8B-2 shipped: live Knowledge
  detail, the 4 sample pages collapsed into one. v13's last_ci
  "in_progress @ 75e09ef" is corrected: 75e09ef was green.
- v15 @ 41f187d — 8B-3 shipped (Knowledge list -> detail links, build.js
  updated). Step 8 is complete; Step 9 (AI) is next.
- v16 @ 4441fd5 — 9A shipped (backend 21be62a): AI executions loads in one
  call and is fully translatable. 9B (Memory Center) is next.
- v17 @ b8c8724 — 9B shipped (Memory Center live and translatable, no
  backend change). 9C (Chat settings) is next.
- v18 @ d4af282 — 9C shipped (Chat settings live and translatable, no
  backend change). 9D (AI Catalog and Agent Network) is next.
- v19 @ 4d4bd81 — 9D shipped (AI Catalog live and translatable, no backend
  change). Agent Network belongs to AI Center (9E), which is next.
- v20 @ e7f245f — 9E shipped (AI Center: all static text in Persian; the
  three core tabs translated at runtime; data-live-keep fix). 9F next.
- v21 @ 192c302 — 9F shipped (Command workspace live; core runtime text
  translated; debt V5-command-workspace-runtime-fa). Step 9 is complete;
  Step 10 (Visibility) is next.
- v22 @ 79a19fb — Step 10 shipped (AI Visibility, its full report and AI
  access live and translatable, no backend change; 4 debt rows). Step 11
  (Commerce) is next.
- v23 @ 196c733 — rebrand (e3709ce), Step 11 Products (e0da56f) and 9E-2
  (ca0ec2d + 196c733) shipped. Step 12 (Website + Auth) is next.
- v24 @ 6965956 — native apps and Device Intelligence merged from
  claude/nice-fermi-du1d71 (5 conflicts resolved, 71 files rebranded).
  Step 12 (Website + Auth) is next.
- v25 @ 622d417 — Step 12 shipped: 12A live auth screens (a520f3e), 12B
  website screens translated (622d417). Step 13 (Settings) is next.
- v26 @ 889db79 — Step 13 shipped: 13A live view + top-bar language fix
  (3c3c5af), 13B account and organization (48e7073), 13C translation and
  tests (889db79). Step 14 (Admin) is next.
- v27 @ 26e1829 — Step 14 shipped: 14B platform admin API and auth
  (0fe44e1), 14A/14C live admin screens and user detail (26e1829). The
  whole Step 5–14 phase is finished.
- v28 @ 745a087 — final polish shipped: debt (bacec45), design (1e1c69a,
  f8599a7), native apps (b9c9e9b), real-key e2e (745a087). All Steps
  (5-14) and final polish (Debt, Design, Apps, E2E) are complete.
- v29 @ afb9d8d — release phases shipped: remaining-screens design
  (3bfcfb3), app dependencies (7ddb7ac), docker-compose deployment + CI
  (9953211), one-click real-key script (afb9d8d).
- v30 @ d3d8e37 — debt priority 1 (d4fab6e), device-test polling
  (b5fdcf7), debt priority 2: product form (27b166b), access rule edit and
  delete (7ab8606), visibility aggregates backend (5eab4ab) and screen
  stats (d3d8e37). Priority 2 is 100% complete.
- v31 @ 19e5fc4 — pre-release fixes: confirmed sign-in email change
  (ee50657, migration 0053; V5-self-email-verification CLOSED) and
  UTC-safe telemetry test dates (19e5fc4). No critical issue open.
- v32 @ f26fe15 — Phase A: access rule create (9500bcd), report breakdowns
  (f43c7a9), font picker (fe7f65a), sign-up website (f3f8f5a, migration
  0054), sign-up opt-in (f26fe15, migration 0055). Four debts CLOSED;
  V5-visibility-detail-aggregates still partial. Phase B (real keys) next.
- v33 @ 7829c9b — Phase B (debt, no schema change): products offer summary
  (3b2a2c1), agent decisions (25dfc02), observations by platform (7829c9b).
  Three debts CLOSED. Next: Phase B-2 (schema changes, approved per item).
- v34 @ a82ea59 — Phase B-3 (debts, no schema change): 7 code commits
  (b48df8a, 44796d1, 997e43a, 43d959e, a664f8b, 6f25ae4, a82ea59) and 2
  register corrections (b330404, 9343221); 13 rows CLOSED, 54 OPEN. Next:
  Phase B-4 (schema) or the runtime-Persian steps.
- v35 @ d89f64b — Phase A, Phase B, Phase B-4 Task 1/2 committed (624aa78,
  d89f64b). Task 3 built and uncommitted (held for audit). Security audit
  has 14 unvalidated candidates, 3 touching auth. Architecture doc added and
  corrected (8d28ce9, 49b02af). A3 corrected + V5-tenant-isolation-composite-fk
  added (aef4be6). Handoff to new chat.
- v36 @ cfa93a7 — Phase B-4 complete: Task 3 admin trash (cfa93a7,
  migration 0058). Security audit run-1 complete: no Critical/High; 2 Medium
  [AUTH] + 3 Low logged as SEC-* rows (0f4012f). 58 OPEN.
- v37 @ 0b90da1 — Rule 22 added. SEC-login-code-lockout option B shipped (d6c5a20 .. 4226539; OPEN
  partial until the email link). JSON-LD High fixed (8e99e67) with a plugin CI job (78d2d11) and a
  round-trip test (0b90da1). Archived sites disconnect their WordPress installation (d4e8970). OPEN count
  rule recorded; 59 OPEN (v36's 58 was a pattern miss: P9-woo-ambiguity). Next: Phase 4.

## 10. Historical context (from two prior sessions)

Merged from extractions of chat #1 (older) and chat #2 (newer).
Where they disagreed, chat #2 won. Contains ONLY knowledge that cannot
be re-derived from repo, git log, or current code.

### 10.1 Historical locked decisions (done, not active)

- ADR-024: no invented composite scores. UI shows discrete counts.
- "Needs human review" main number = review.conversions + review.claims_conflicting,
  note "X conversions + Y claims in conflict".
- Live-mode review card loses its href (waiting-on-person panel hidden).
- Persian translation for dynamic summary notes: regex extended for
  multiple $n captures, Persian digits, ٬ thousands separator.
- Pin CI runner ubuntu-24.04 (ubuntu-latest migration began 2026-10-19).
- CI upload storage: AIOL_SOURCE_STORE=${{ runner.temp }}/aiol-sources
  at step level (runner ctx rejected at job level).
- Coverage gate raised to 92% (observed 93.28% left ~1.28 margin).
- checkout/setup-python/upload-artifact @v7 (v5/v6 still Node 20).
- asyncio_default_fixture_loop_scope = function in cloud-core/pytest.ini.
- Language/theme pickers track user-touched during prefs load; late
  saved prefs don't overwrite.
- .gitignore: cloud-core/.coverage, cloud-core/coverage.xml, .impeccable/.
- Glossary finalized: Sources 20+ rows (272 words via check-persian),
  Knowledge 30 rows. Terms: پرونده دانش، تعارض، شاهد/شواهد، منبع، سند،
  تبدیل سند، منشأ، نسخه، شکاف دانش، ارزیابی تحریریه، حالت نمایش.
- Sort labels direction-explicit: "Most claims" / "Most evidence" (7A3b).
- 11 debt entries for 7B dropped elements: Archive, Delete, version badge,
  Knowledge tab, Claims tab, History tab, Artifacts tab, Evidence tab,
  Provenance tab, research projects, gaps affected.
- Add source = 2 cards only (Upload, URL). Dataset & Site article removed
  (no backend ingestion), debt entries.
- Users toolbar "View" aria-label stays English (debt V5-users-view-aria-label).

### 10.2 Gotchas and lessons learned

Bidi / codepoints:
- Persian codepoints in chat display reverse or truncate (02634, 0632F
  malformed). Always verify via Python byte read or check-persian.js.
- Intl.NumberFormat for Persian digits requires Number, not string.
- Arabic digits for HTTP codes wrong — protocol identifiers use Latin
  digits inside <bdi>.
- Arrow-only sort labels (↑/↓) ambiguous in RTL; screen readers lose
  A–Z. Use «نام (الف تا ی)» / «نام (ی تا الف)».

Shell / PowerShell:
- grep -c $'\r' in "$(…)" doesn't expand \r; matches every line. Use
  Python byte-count for CR/LF.
- PowerShell pipe into git commit -F adds BOM to subject. Use bash
  heredoc; byte-check subject post-commit.

SQLAlchemy / models:
- __table__.columns vs inspect(Model).column_attrs differ
  (metadata_ vs metadata). Use column_attrs for Python attribute names.
- hasattr(Model, col) true for relationships/properties which ORDER BY
  crashes on. Systemic test uses column_attrs + per-model parametrization.

Harness / Playwright:
- index.html has mixed CRLF/LF line endings. Edits must preserve per-line
  EOL, else whole-file diff noise.
- Playwright local 1.64.0-alpha, CI pins 1.56.1. Do not re-install.
- Playwright MCP profile locked / Chrome fails. Use bundled headless
  Chromium scripts.
- file:// origin null breaks CORS. Serve harness over HTTP for live tests.

CI:
- CI PermissionError /var/lib/aiol came from default
  AIOL_SOURCE_STORE=/var/lib/aiol/sources. Runner can't write there.
- Only graphify-src/02-core-tool-full-repo/.github/workflows/ci.yml is
  real CI; root has no .github.
- Full CI ~12 min. Local full suite 15–30+ min, memory-tight.
- GitHub Actions logs/artifacts require login; gh not installed. Need
  user to paste logs or local repro.
- Sample Sort button cycles 3 states (0 → A–Z → Z–A → 0); needs 4 FA
  rows (Name A–Z, Name Z–A, Sorted by Name A–Z, Sorted by Name Z–A).
- Sample-mode status link and search counter write English runtime text;
  observer translates only FA-keyed strings.
- STATUS_LABEL bug: old code read badge.textContent (Persian in fa) and
  never restored English. Fix: STATUS_LABEL map of English keys.
- Sample mode content display:none until .is-active; static never paints.
  Use dynamic counter templates only.

Migrations / hooks:
- PostgreSQL UnsafeNewEnumValueUsage: when a migration compares an enum
  column to a value added in the same transaction (e.g. 0014 adds
  'document_ingestion'; 0047 uses it in a WHERE, and env.py runs all
  migrations in one transaction), the migration fails on a fresh DB.
  Cast to ::text or use autocommit_block(). Local dev never catches
  this; only CI's fresh-DB run does. Pre-push fresh-DB upgrade-head
  check is now routine.
- Pre-commit hook runs pytest against the WORKING TREE, not staged
  content. Any uncommitted file (e.g. half-built model) can block an
  unrelated commit. For multi-file sub-steps, either finish the whole
  set before committing or stash the in-progress files (byte-check the
  restore).

Session / memory:
- Pause / partial-session recovery: if a step ships but memory was not
  written, the drift check reports STATE DRIFT (anchor = new hash, §3
  sha = old hash). Resolve by writing the pending memory, not by
  reverting. Verify CI on the anchor commit first; if green, memory
  reflects it; if red, do NOT write memory (the drift is a signal that
  a red commit exists).
- NOT_TRACKED overloading: means "backend doesn't track this stage at
  all" (evidence, knowledge) when detail is null, and "didn't run
  because conversion failed" (structure, ocr on FAILED/UNSUPPORTED)
  when detail says so. UI must disambiguate by detail.
- Rule 1 discipline in check messages: when approving a plan, do not
  override it in a later check message. If a check contradicts
  Section 4/D21 (e.g. "upload/security must always stay derived"),
  that contradicts the approved plan. Either amend the plan
  explicitly or accept it. This session had one such contradiction:
  D26 corrected my message, not the code.
- Merge semantics: stage-rows override derived per stage_key when the
  row exists for the latest job; upload/security rows only exist for
  initial uploads (D15), so reprocess and URL jobs naturally stay
  derived. The unique constraint on (sync_job_id, stage_key)
  guarantees one row per stage.
- Memory commit ordering: when a step's memory (vN) is written before
  CI completes, §3 records "in_progress". vN+1 updates it to green. Do
  not amend a docs commit for one line; do not create a standalone
  docs commit just for a CI status change.
- i18n infinite loops: never map an English key to an identical FA
  value (e.g., "OCR": "OCR"). The mutation observer will rewrite the
  text node endlessly. Use .identifier or skip the FA entry instead. No
  static check catches this; only browser tests do.
- i18n status label conflicts: the FA key "Open" was already mapped as
  a verb ("to open"). For gap statuses use "Still open" to avoid the
  clash. Check an existing key's meaning before reusing it for a value.
- Live screens that rebuild their own breadcrumbs and header need a CSS
  rule `body[data-live="on"] #screen-X > .breadcrumbs, ... > .page-header
  { display: none !important; }` (next to the detail/processing/
  provenance rules); without it the sample header shows above the live
  one. A browser test must check that every non-live child is hidden,
  breadcrumbs and header included (gap.js once skipped them and missed
  this).
- i18n-coverage.js used a lazy regex for [data-debt-hidden] that
  stopped at the first closing tag of the same name, so a hidden card
  with nested <div>s leaked its inner strings. It now counts nesting
  (dropDebtHidden, 8B-2).
- Dropdown option text stays English in Persian: the Persian layer's
  KEEP_LATIN includes `select`, so <option> text is never translated.
  Give options readable English labels (API values stay in `value`);
  i18n-coverage still counts static option text, so those strings get
  FA rows anyway. A label that must change with the language belongs
  outside the select.
- data-live-wired on a screen hides every direct child that is not
  .page-header, .breadcrumbs, .live-panel or [data-live-keep] while
  live mode is on. A screen whose live body sits outside its live panel
  (#cat-body, #aic-body) must carry data-live-keep, or the whole live
  content disappears. Text checks still pass on hidden nodes, so a test
  must assert the body is visible (or click inside it).
- A screen in the generic SCREENS map is marked data-live-wired by the
  loop, so every direct child without data-live-keep disappears in live
  mode — Settings lost its three working cards that way until 13A. When a
  screen mixes sample cards and live cards, mark every card that should
  stay; check visibility in live mode, not just text.
- N+1 hides in "detail after a list" code: Research engine reads each
  found source's detail one by one (Promise.all over ids). Rule 17 fix is
  a batch read on the backend (details for a list of ids, or inside the
  run result), never more parallel calls; until then it is a debt row
  (V5-research-sources-n-plus-one).

### 10.3 Reversals and abandoned approaches

- sudo mkdir /var/lib/aiol && chmod 777 → security anti-pattern. Replaced
  by AIOL_SOURCE_STORE=${{ runner.temp }}/...
- job-level env AIOL_SOURCE_STORE → GitHub rejects runner context.
  Replaced by step-level env.
- ubuntu-latest → Ubuntu 26 migration broke. Replaced by ubuntu-24.04.
- Local Docker full-suite repro for CI diagnosis → too slow, cleaned up.
- Playwright MCP browser → profile locked. Replaced by bundled scripts.
- 8-count overview in Live mode → duplicated Sources, ~10 requests.
  Replaced by 4-card summary only.
- 3 sample source detail pages collapse to 1 → only 1 exists.
- Remove Sources sample rows → Knowledge kept samples. Replaced by keep
  7 rows with 5 fixes.
- English-first 7B2b, add FA later → 2nd i18n-coverage rule catches it.
  Replaced by 7B2b ships own FA from 7B2a.
- Add source 4 cards → no backend ingestion for Dataset/Site. Replaced
  by 2 cards + debt.
- Force-push to fix BOM → shared branch, CI running. Leave BOM, fix
  during natural rebase; harden process.
- «پژوهش گیاهی» for plant → inconsistent. Replaced by «گیاه».
- Row 3 "Showing all 8 sources." static fallback → screens display:none
  until .is-active. Replaced by dynamic templates.
- Row 21 "View" as new FA key → reuse Knowledge's «حالت نمایش».
- --require repeated flags → arg() used indexOf, only first read. Replaced
  by args() + dedupe (7A4a).
- check application/pdf via <(…|identifier)\b → identifier is class, not
  tag. Replaced by class-based regex.

### 10.4 Historical context (env, setup, non-code)

- User on Windows PowerShell at C:\Users\Hamed\Downloads\1- AI-Operating-Layer;
  real nested repo is graphify-src/02-core-tool-full-repo.
- AIOL includes separate website, dashboard prototype, FastAPI AI Core,
  WordPress plugin.
- Larger goal: all dashboard screens backend-connected, fully bilingual
  Persian/English with RTL + Persian digits, tested, visually elevated
  using Impeccable/design-taste.
- Docker Desktop/WSL intermittent issues; low memory when API server +
  harness + Playwright/Chrome ran together; background servers reaped.
- Docker Desktop must be manually started for local Postgres tests.
  Postgres in aiol_postgres container.
- AI Core dev server typically uvicorn at 127.0.0.1:8010 (some 8000).
- GitHub API unauth limit 60 req/hr. User often checks UI manually.
- The AIOL repo is at C:/Users/Hamed/Downloads/1- AI-Operating-Layer/
  graphify-src/02-core-tool-full-repo. Do not run git from
  C:/Users/Hamed (the home directory contains an unrelated .git with
  personal files that must never be touched). Always `cd` into the
  repo path first, or use absolute paths.
- Alembic venv: cloud-core/.venv/Scripts/alembic.exe (Windows path).
  The repo-root .venv does not exist. To run alembic current:
  `cd cloud-core && .venv/Scripts/python -m alembic current`.

### 10.5 Open threads (outside current 7-series)

- 7B2 full detail with backend for Archive/Delete/version/tabs — needs
  backend design for source archive state + per-source tabs filter +
  version history.
- 7C Processing — done (see §4). 7D and 7E remain.
- 7D Provenance (frontend only, 3+3N calls).
- 7E Add source (Upload + URL only, ~1h).
- Step 8 (Knowledge tools) complete: 8A, 8B-1, 8B-2, 8B-3, 8C, 8D.
  V5-matrix-coverage-runtime-fa is OPEN.
- Step 9 (AI) complete: 9A-9F done (V5-ai-center-runtime-fa and
  V5-command-workspace-runtime-fa open).
- Step 10 (Visibility) complete @ 79a19fb; Step 11 (Commerce: Products)
  complete @ e0da56f; 9E-2 complete @ 196c733; Step 12 complete @ 622d417.
  Step 13 complete @ 889db79; Step 14 complete @ 26e1829.
- The entire Step 5–14 phase is finished. Debt priorities 1 and 2 are
  complete (v30); the pre-release fixes are done (v31). Next step: Project
  is ready for release. Optional: test with real API keys, build Windows
  installer, or address minor debts.
- Design elevation across all screens — baseline Knowledge critique
  started; no fixes yet.
- Full E2E of Memory Center, AI providers, Agent Network — not tested;
  no API keys; needs credentials + targeted tests.

### 10.6 ADRs, constants, and invariants

- ADR-024: no invented composite scores.
- check.js enforces 33 static UI checks, incl. "no invented composite
  score". Keep it passing.
- CI uses pgvector/pgvector:pg16 (migrations enable vector extension).
- derived_status precedence in /sources/overview:
  failed > processing > completed > abstract_only > reference_only.
  last_activity_at = GREATEST(source.updated_at, MAX(documents.updated_at)).
- Knowledge finished = published AND 0 conflicts AND 0 gaps AND 0 pending
  evidence AND status IN (approved, published); "approved" doesn't exist
  on knowledge objects, so effectively published. Implemented as
  status = published.
- source_type is free-text (not enum). Known values: plant, ingredient,
  compound, topic, product, concept, scientific_paper, book, pdf, website,
  government, dataset, first_party, review, news, lab_report, user_upload,
  supplier_document. Unknown types render raw English in <bdi>.
- Sources sample table = 7 columns (Source, Status, Knowledge, Claims,
  Evidence, Updated, Actions/Open). Live also 7 (Open 7th, header
  screen-reader-only). Hash query: #screen-sources?status=.
- e2e/seed.py seeds one org. e2e/seed-edge-cases.py seeds 5 edge states.
  Cleanup = SQL DELETE FROM organizations (no org-deletion API; cascade
  verified across 121 tables).

- v38 (uncommitted session): F-1 owner filters added for chat AIJobs, working memory, executions, and currently linked research/gap records; privacy regression tests expanded but not run (pytest/dependencies unavailable). F-2 deletion lifecycle audited; finding remains OPEN because request cascade removes research ownership provenance and derived data still persists.

## 2026-12-07 — Support channel media implementation (ChatGPT branch)

Commit `3a79440075a25b8569c9e77c25ee097420b0f770` extends the existing Telegram/WhatsApp support-ticket adapters to receive and deliver supported files. Inbound webhook media is verified, deduplicated before download, restricted to HTTPS provider hosts, bounded to 5 MiB, and stored as an owner-scoped ticket attachment; WhatsApp media SHA-256 is checked when provided. Admin reply attachments use the durable channel outbox; WhatsApp media sends require the active 24-hour service window. The existing attachment migration is reused; no schema migration was added.

Python AST parsing passed for the three changed Python modules. Ruff is unavailable in the environment. Project tests, migrations, browser checks, and live Telegram/WhatsApp sends were not run. The latest hosted workflows failed with empty steps/null logs; their CI status is not green and cannot currently identify a code assertion failure. Provider credentials/webhook setup and laptop end-to-end verification remain open.
