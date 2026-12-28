# 2026-12-24 — CI analysis and ChatGPT branch sync

- **Date:** 2026-12-24 (Asia/Tehran)
- **Scope:** Read-only analysis of GitHub Actions for `hamedbiglari/AI-Operating-Layer`, plus a force-reset of branch `ChatGPT` to the tip of `integration/aiol-unified-20261222`. No AIOL V2 coverage controller task was attempted or completed in this report.
- **Controller version / command scope:** n/a — this report covers repository CI and branch operations, not the V2 coverage controller.
- **Evidence type:** User-supplied CI output from a local `gh` session, plus a user-executed branch ref update. Not controller-recorded evidence for any V2-TASK.

## Task IDs

None of the five auth tasks (`V2-TASK-00023`, `00091`, `00145`, `00440`, `00441`) were attempted or completed in this report. They remain pending post-rebase controller evidence.

## Confirmed findings

### Backend CI before sync

- Run `51264361439` on branch `ChatGPT` at commit `7215fcd753cb` (2026-12-23): 54 test files, ~294 failing tests in clusters:
  - `TypeError: create_ingestion_job() missing 1 required keyword-only argument: 'source_id'` — production bug at `cloud-core/app/api/v1/document_intelligence.py:223`, `cloud-core/app/services/workspace_service.py:393`, `cloud-core/app/api/v1/admin.py:742`. `create_ingestion_job` is defined at `cloud-core/app/services/ingestion_job_service.py:86` with `source_id: UUID` keyword-only and required on both branches.
  - `WalletBillingConfigurationError: Missing configured token price for test_provider/test-model` (and `anthropic/m`) — CI environment does not seed token prices; the billing guard behaves as designed.
  - `test_auth_session.py` — ~20 tests return 503 instead of 202; session subsystem unavailable in CI.
  - `test_acceptance_taranjabin.py::test_the_whole_taranjabin_workflow` — 404 Source not found.
- Same failure set repeats on commits `55c5a0b`, `ed0b056` (2026-12-18) — baseline failures, not a regression.

### Backend CI on integration branch

- Run `51272657337` on branch `integration/aiol-unified-20261222` at commit `fe344b9296b1` (2026-12-23): 2760 passed, 0 failed. Only failure: coverage gate `--cov-fail-under=92` in `.github/workflows/ci.yml`. Actual: 90.11% statements (TOTAL 35362, 3498 missed).
- At `fe344b9296b1`, all four `create_ingestion_job` call sites pass `source_id` (verified in `document_intelligence.py:228`, `admin.py:744`, `documents.py:366`, `workspace_service.py:398`).

### Client suite CI

- Four runs examined (`51272657328`, `50289457889`, `50287455519`, `50287572972`). In every run, only the macOS-hosted jobs (`Package — macOS universal`, `Build — iOS simulator`) are `conclusion=cancelled`; all other jobs succeeded. Annotation: "The job was not acquired by Runner of type hosted even after multiple attempts" plus a notice on macOS arm64 runner capacity. `clients.yml` has `fail-fast: false` and no `concurrency`.
- This is a GitHub-hosted runner availability issue, not a code or workflow defect.

## Branch sync operation

- Compare of `ChatGPT` (`7215fcd753cb`) vs `integration/aiol-unified-20261222` (`fe344b9296b1`): `status=diverged`, `ahead_by=16`, `behind_by=26`. ChatGPT had 26 doc-only commits touching 4 files (`README.md`, `docs/master-spec/AIOL_DEVELOPMENT_HISTORY_FA.md`, `docs/master-spec/AIOL_FOUNDER_EXPLANATION_FA.md`, `website/about.html`). Integration had 16 commits touching 232 files.
- Action: force-reset of `ChatGPT` to `fe344b9296b1788bda266924ece0d6edfa6bc6b5` via `PATCH /repos/hamedbiglari/AI-Operating-Layer/git/refs/heads/ChatGPT` with `force=true`.
- Old tip preserved at SHA `7215fcd753cb55f96deab1c4981f7a3613df4199` for rollback; tag `archive/chatgpt-docs-2026-12-24` planned but not yet created at the time of this report.

## Post-sync CI

- Backend CI `51542877361` on branch `ChatGPT` at `fe344b9296b1`: `conclusion=failure`.
  - job `test`: `failure` — `FAIL Required test coverage of 92% not reached. Total coverage: 90.11%`; `2760 passed in 1074.89s (0:17:54)`.
  - job `Deployment stack (docker compose)`: `success`.
- WordPress plugin CI `51542877374` and `51542866974`: `success`.
- Client suite CI `51542877435` and `51542867158`: not yet inspected at the time of this report.

## Counts (from supplied CI output only)

- Backend CI, integration branch (`51272657337`): 2760 passed, 0 failed.
- Backend CI, ChatGPT branch before sync (`51264361439`): ~294 failed tests across 54 files.
- Backend CI, ChatGPT branch after sync (`51542877361`): 2760 passed, 0 failed, coverage gate failed at 90.11%.
- Coverage (integration branch, from CI log): 90.11% statements (35362 total, 3498 missed). Branch coverage not extracted.
- Full-regression result: failed on all three branches due to the 92% coverage gate on `integration` / post-sync `ChatGPT`; failed on pre-sync `ChatGPT` due to ~294 test failures.

## V2 coverage controller status

- Five auth tasks (`V2-TASK-00023`, `00091`, `00145`, `00440`, `00441`) remain not complete. No successful post-rebase controller run for `auth.py` hash `337ad9de5d8c67037387dd35bd8c0069417f2d2594b35220bc05d459bdc79e9e` has been presented.
- A long DeepSeek-backed controller run of 336 tasks was started on 2026-12-24 and was still in progress at the time of this report.
- Historical projection 92.5684% / 79.2576% remains historical, not current.

## Next actions

1. Create archive tag `archive/chatgpt-docs-2026-12-24` at `7215fcd753cb55f96deab1c4981f7a3613df4199` on `AI-Operating-Layer` before any branch deletion.
2. Inspect Client suite CI `51542877435` on `fe344b9`.
3. Decide policy for the 92% coverage gate: raise coverage, temporarily lower the gate (recorded in a decision log), or keep it as-is.
4. Wait for the in-progress V2 controller run and capture exit code plus per-task lines for the five auth IDs.