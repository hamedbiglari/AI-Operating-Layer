# Coverage Controller — Location, Protection and Portable Package (master prompt section 32)

**Updated:** 2026-12-25
**Status:** VERIFIED (portable package created and restore-verified in isolation)

## Located workspace (read-only)

| Item | Value |
| --- | --- |
| Workspace | `D:\AIOL\Coverage-Controller-V2` |
| Size | 361.9 MB · 35,606 files |
| Engine (active) | `engine\AIOL-Coverage-Controller-V2-10-Resilient.py` |
| Config | `config.json` (version 2.0; `source_root` = `D:\AIOL\DeepSeek-Workspace\Backend-20261217-144835\cloud-core`; required line/branch coverage 100) |
| Resume launcher (original) | `D:\AIOL\Resume-Coverage-Controller.ps1` |
| Checkpoints | `checkpoints\source-manifest.json` (38,735 bytes) |
| Snapshots | `snapshots\v2-06b-20261218-222055` |
| Queues | `queue\master-queue.json`, `contract-queue.json`, `function-queue.json`, `pilot-generation-queue.json` |
| Dependencies | `tools\hypothesis-runtime\` (Dockerfile + smoke test); Docker image `aiol-coverage-controller:v2-hypothesis`; host Python `.venv` under `source_root` |

**Protection rules (still in force):** do not modify, move, delete or interrupt the original
workspace, its state, queue, snapshots, checkpoints or workload. This session only *read* it
(robocopy source) and executed no controller workload.

## Portable package (created 2026-12-25)

| Item | Value |
| --- | --- |
| Package root | `D:\AIOL\portable\Coverage-Controller-V2-20261225` |
| Payload | `controller\` — full copy (35,606 files, 361.9 MB) |
| Integrity | `MANIFEST.sha256` (SHA-256, 35,606 entries) + `manifest.json` |
| Restore script | `Restore-Coverage-Controller.ps1` (copy + verify, or `-VerifyOnly`) |
| Resume launcher | `Resume-Coverage-Controller.ps1` (parameterized; no credentials embedded) |
| Instructions | `README-RESTORE.md` |

**Credentials:** none found in the controller tree (no secret-like filenames; content scan only
matched test fixtures). The resume launcher expects the DPAPI key + locked `config.toml` in
`%LOCALAPPDATA%\AIOL-GapGPT-Locked` (or `AIOL_GAPGPT_LOCKED_DIR`), supplied separately — never
packaged.

### Restore verification (isolation)

- Target: `D:\AIOL\restore-test\Coverage-Controller-V2-20261225` (empty dir)
- Result: `Verified files: 35606 / 35606 (missing=0, mismatch=0)` → `INTEGRITY OK` (219.3 s)
- Also verified: both PS1 scripts parse (`Parser::ParseFile` OK); all 9 engine `.py` files parse
  (`ast.parse` OK); no controller workload executed.
- `D:\AIOL\Coverage-Controller-V2` was not modified; no controller process was interrupted.

## Historical note

The previous record (2026-12-25, earlier) reported the workspace as absent because only this
worktree was searched. A later read-only scan located `D:\AIOL\Coverage-Controller-V2`; the
blocker was stale and R-032 is now VERIFIED.
## Incremental integration package (created 2026-12-25)

| Item | Value |
| --- | --- |
| Package root | `D:\AIOL\portable\Coverage-Controller-V2-Integration-20261225` |
| Payload | `incoming\` — 88 files (42 new, 46 modified; 3,085,117 bytes) from the 47-section master prompt + final verification |
| Manifest | `manifest.json` (per-file change type, SHA-256, source revision) + `MANIFEST.sha256` (88 entries) |
| Launcher | `Start-PostRestart.ps1` (`-VerifyOnly` or `-TargetRoot <consolidated-repo-root> -Apply`) |
| Apply / rollback | `Apply-Integration.ps1` (hash-verified copy + timestamped backup) / `Rollback-Integration.ps1` |
| Instructions | `README.md`, `INTEGRATION-PLAN.md`, `POST-RESTART-EXECUTION.md`, `ROLLBACK.md` |
| Historical state reference | `controller-state-reference.json` (read-only inventory of controller root, queue hashes, snapshot names, config hash) |

**Verification:** PS1 AST parse OK for all three scripts; `Start-PostRestart.ps1 -VerifyOnly` ->
`Package integrity OK: 88 / 88 files`; `Apply-Integration.ps1 -WhatIf` confirmed no writes.
Historical controller `D:\AIOL\Coverage-Controller-V2` and portable package
`D:\AIOL\portable\Coverage-Controller-V2-20261225` were not modified; queue/snapshots preserved.
Apply only after owner repository consolidation; never write into controller state roots.