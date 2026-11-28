# AIOL Project Cursor — Cross-Agent Continuity

**Last updated:** 2026-11-28 (Asia/Tehran)
**Purpose:** the short, current handoff for Codex and Claude. This file records the latest known work and must be updated at each meaningful handoff. It does not replace the historical memory, debt register, ADRs, or phase gates.

## Start every continuation here

1. Run `git status --short`, `git branch --show-current`, and `git rev-parse HEAD` from the repository root. Preserve all existing changes.
2. Compare the result with this cursor. The values below are a checkpoint, not a reason to reset, stash, or reject newer work.
3. Read only the relevant diff, source, test, and `docs/ai-context/AIOL_MEMORY.md` sections. For graph work, follow `AGENTS.md` Graphify guidance and the owner’s graph requirements.
4. Before ending a session, update this cursor with verified facts, files touched, checks run, blockers, and the next exact action. Never record a user-pasted result as if this session ran it; identify it as owner-reported evidence.

## Repository checkpoint

- **Repository:** `C:\Users\Hamed\Downloads\AI-Operating-Layer-RESTORED`
- **Branch at checkpoint:** `ChatGPT`
- **HEAD at checkpoint:** `7e9052dc679905cda31bdd2b9a5c14639c39f6d6`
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
- The backend database regression test for relationship scoping was **not confirmed as run** in this checkpoint. Do not infer backend runtime coverage from browser tests.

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

1. Review and stage the setup-kit changes (`AGENTS.md`, this cursor, `NEW_LAPTOP_SETUP.md`, setup manifest, PowerShell installer, and generated lock) as one coherent change. Do not add the private ZIP to Git. Commit/push only when explicitly requested.
2. Verify the private ZIP on the source laptop with `Get-FileHash`; it should match the lock checksum. Keep a second encrypted backup location.
3. Before declaring the kit release-ready, test restore and `-VerifyBaseline` on a disposable Windows profile/device; do not overwrite differing existing skills. Then update the kit documentation/version when any dependency or setup behavior changes.
4. Resume the knowledge-graph feature by re-reading current Git status and its specific diff. Verify UI behavior and backend scoping from source, then compare implementation with the full owner graph requirement and mark each item `implemented`, `verified`, `open`, or `unknown`.
5. Review the relationship-scoping regression test and approved disposable-database procedure before any DB-backed run. Preserve chat privacy, organization scoping, provenance, and accessibility.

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
