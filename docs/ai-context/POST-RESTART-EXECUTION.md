# Exact Post-Restart Execution Sequence

**Checkpoint date:** 2026-12-25 (Asia/Tehran)
**Worktree:** `C:\Users\Hamed\Downloads\AIOL-CI-335748dad` (HEAD `335748d`, dirty tree preserved)
**Package:** `D:\AIOL\portable\Coverage-Controller-V2-Integration-20261225`

## Current status at checkpoint

- **34 VERIFIED, 1 PENDING VERIFICATION (R-033), 1 DEFERRED (R-034 Android)**.
- R-033: owner reported **Windows shortcut access denied**. Installer hashes are unchanged.
  The startup failure is **not fixed** and must not be claimed fixed.
- Coverage: line-only baseline 88/80/72/51% (combined 68%); after pure unit tests
  88.2/80/72/53.7% (combined 68.9%). Branch coverage not measured in baseline. **100% line and
  branch coverage NOT achieved.**
- Acceptance: 639 passed, **1818 skipped**, **6 failed** (1 DB-env, 5 Windows MAX_PATH).
- Hook repair, Claude-Mem deactivation, compaction config, R-032 portable package and sorting
  regression fix are already recorded in `docs/ai-context/SESSION-20261225-FINAL-VERIFICATION.md`.

## Remaining obligations (must stay explicit)

1. **1818 skipped tests** — rerun and resolve/classify once Docker + pgvector PostgreSQL is
   available; preserve the disposable-database rule.
2. **6 failed tests requiring resolution** — 1 DB-env (`test_gate_migration.py`) and 5 Windows
   MAX_PATH >260 (`test_original_retention.py` ×4, `test_support_channel_delivery.py`).
3. **Genuine 100% line and branch coverage** for all new/modified production code from the
   47-section prompt, including knowledge_internal_link_service, knowledge_consistency_service,
   knowledge_gap_service and knowledge_update_service. Do not weaken assertions, lower
   thresholds, manipulate exclusions or fabricate coverage.
4. **Windows installer startup fix and owner acceptance** — investigate shortcut access denied,
   fix, rebuild only if required, update hashes, then obtain owner acceptance.
5. **Hook verification in a fresh Codex session** — confirm no claude-mem hook timeout and
   measure the preserved impeccable hooks.
6. **Measured compaction improvement** — record actual post-change compaction duration/token
   reduction from the next real compaction; no artificial benchmark.
7. **Incremental controller integration after consolidation** — apply this package only after
   owner consolidates the repository; preserve historical controller queue/snapshots.
8. **Final comprehensive acceptance** — backend, frontend, API, database, migration, security,
   integration, browser and Windows acceptance.
9. **Android R-034 deferred** — do not start until owner completes Windows testing and explicitly
   authorizes Android development.

## Post-restart sequence

### Step 0 — Confirm checkpoint and clean session state

```powershell
cd C:\Users\Hamed\Downloads\AIOL-CI-335748dad
git rev-parse HEAD
git status --short
Get-Content -Raw docs\ai-context\implementation-task-queue.json
```

Expected HEAD: `335748dad9b7a88fa3a0b48bd3fcdd8a70febf58`. Preserve the dirty tree; do not
commit/push/merge/reset/stash/delete.

### Step 1 — Verify hook behavior in a fresh Codex session

```powershell
Get-Content -Raw C:\Users\Hamed\.codex\hooks.json
```

Confirm: no `claude-mem` hook group remains; the two impeccable hooks (PostToolUse + Stop) are
present. Run a trivial tool call in the fresh session and record hook exit status and elapsed
time. Do not re-enable claude-mem; do not attempt authentication.

### Step 2 — Measure compaction improvement

After the next real context compaction, inspect Codex logs for `ContextCompaction` duration and
token count. Record the measured result in `docs/ai-context/SESSION-20261225-FINAL-VERIFICATION.md`
(or the next session checkpoint). Current config in `C:\Users\Hamed\.codex\config.toml`:
`model_auto_compact_token_limit = 180000`, `tool_output_token_limit = 8000`. No measured savings
exist yet.

### Step 3 — Verify the incremental integration package

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AIOL\portable\Coverage-Controller-V2-Integration-20261225\Start-PostRestart.ps1 -VerifyOnly
```

Expected: `Package integrity OK: 88 / 88 files` and historical controller reference read-only.

### Step 4 — Apply after owner repository consolidation

Only after the owner consolidates the repository (not before):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AIOL\portable\Coverage-Controller-V2-Integration-20261225\Start-PostRestart.ps1 -TargetRoot "<consolidated-repo-root>" -Apply
```

Dry run first:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File D:\AIOL\portable\Coverage-Controller-V2-Integration-20261225\Apply-Integration.ps1 -TargetRoot "<consolidated-repo-root>" -WhatIf
```

The apply script verifies all hashes, backs up existing files, copies the 88 files, verifies
post-copy hashes, and prints the rollback command. It refuses to write into
`D:\AIOL\Coverage-Controller-V2`, the portable historical package, or any controller state root.

Rollback if needed: see `ROLLBACK.md` in this package.

### Step 5 — Targeted verification after integration

In the consolidated tree, run the smallest affected checks first:

```powershell
cd <consolidated-repo-root>\cloud-core
.\.venv\Scripts\python.exe -m pytest tests\test_sorting.py tests\test_knowledge_service_units.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_publication_integrity.py tests\test_publication_integrity_regression.py tests\test_source_registration_integrity.py tests\test_synthesis_protocol.py tests\test_portable_backup_manifest.py -q
.\.venv\Scripts\python.exe -m alembic heads
```

Expected Alembic head: `0113_knowledge_gap_details`.

### Step 6 — Restore DB infrastructure and close coverage

Owner must start Docker + pgvector PostgreSQL (do not restart Docker/WSL from this session; use a
throwaway database, never `aiol_postgres`). Then:

1. Re-run the 1818 skipped tests and the 6 failed tests.
2. Run coverage with branch measurement for the four target modules and all new/modified
   production code.
3. Add targeted meaningful tests until genuine 100% line and branch coverage is achieved.
4. Record per-module before/after line and branch percentages in the queue and final report.

### Step 7 — Final comprehensive acceptance

Run all applicable backend, frontend, API, database, migration, security, integration, browser
and Windows acceptance tests for the consolidated worktree. Reuse valid existing evidence; rerun
tests affected by changes. Record actual failures and limitations. Do not claim complete
acceptance without evidence.

### Step 8 — Windows R-033 pending verification

Owner-reported symptom: **Windows shortcut access denied**. Installer hashes are unchanged:

- NSIS: `C:\Users\Hamed\Downloads\AIOL-CI-335748dad\apps\windows\src-tauri\target\release\bundle\nsis\AIOL_0.1.0_x64-setup.exe`
  — 1,936,309 bytes — SHA-256 `8F9BD616B02569BBE9C5336B22F015B11A7A6D734CA672E66ABB6162405CD663`
- MSI: `C:\Users\Hamed\Downloads\AIOL-CI-335748dad\apps\windows\src-tauri\target\release\bundle\msi\AIOL_0.1.0_x64_en-US.msi`
  — 2,605,056 bytes — SHA-256 `D0E45852D4B50A75D7DA959A396A3115C1C0C65D60A3DD911BC5D839C56C663F`

Reproduce the shortcut/startup failure, fix it, rebuild only if necessary, update hashes and
evidence, then obtain owner acceptance. Do not claim the failure is fixed before verification.

### Step 9 — Android

R-034 remains **DEFERRED** until the owner completes Windows testing and explicitly authorizes
Android development. Do not run Android toolchain work.

### Step 10 — Final checkpoint

Update `docs/ai-context/implementation-task-queue.json`, `PROJECT_CURSOR.md`,
`SESSION-20261225-FINAL-VERIFICATION.md`, `MASTER_PROMPT_47_IMPLEMENTATION_REPORT.md` and the
final report with verified results. Stop at a safe checkpoint; do not commit/push/merge without
explicit owner authorization.