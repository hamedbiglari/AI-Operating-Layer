# AIOL Coverage Remediation — DeepSeek Handoff Guide

**Purpose:** Continue the existing AIOL V2 coverage-remediation work using the files the user uploads to the DeepSeek web chat. This document is a handoff, not proof that tests have passed.

## Start here

You are helping with an existing Python project and its local coverage controller. You do not have automatic access to the user's Windows desktop, PowerShell, Docker, local PostgreSQL, controller state, or files outside this document and files uploaded in the current DeepSeek conversation.

Before proposing changes, inspect the relevant uploaded production source, generated test, task definition, and failing test output. If a necessary file is missing, name its exact relative path and ask the user to upload it. Never claim that you ran a test on the user's machine.

The user wants to continue broad coverage remediation with DeepSeek Flash while ChatGPT quota is unavailable. The local PowerShell controller is configured to call GapGPT's OpenAI-compatible API. This is separate from the DeepSeek web chat. The web chat cannot invoke the local controller by itself.

## Project and controller

Local Windows controller root:

`D:\AIOL\Coverage-Controller-V2`

The project source root is read from the controller's `config.json`. The main controller is:

`engine\AIOL-Coverage-Controller-V2-10-Resilient.py`

There are 754 contract tasks in the controller queue. The controller persists task state and candidate-test evidence under:

`automation\v2-09\V2-TASK-xxxxx\`

The user does not want production changes pushed to GitHub during this remediation. Do not push source code, create a pull request, or merge anything. The user may share this guide link with DeepSeek. That does not grant access to the local workspace.

## Latest verified rebase

On 2026-12-24 the user successfully ran the rebase installer.

- Source hashes for all 754 tasks were checked and passed.
- The queue was updated for only the five `auth.py` tasks listed below.
- The other 749 task records were retained.
- Source code was not changed by the installer.
- Old state files for the five `auth.py` tasks were backed up and removed so these tasks can be rerun. Their attempt folders were retained.
- Backup directory: `D:\AIOL\Coverage-Controller-V2\automation\v2-09\rebase-backup-20261224-095117`
- Current `auth.py` SHA-256: `337ad9de5d8c67037387dd35bd8c0069417f2d2594b35220bc05d459bdc79e9e`
- Original `auth.py` SHA-256: `5b419f56d84c881c8e9317b55dc7e4cd4d5896be94cb8fe0764e0431697a2d69`

The queue-point rebase was derived from the exact source diff. The modified file had three multi-line `HTTPException` calls expanded to carry response headers. Coverage.py parsing confirmed the mapped source has the same 272 executable statements and 306 arcs. Treat the rebase as queue alignment, not as a test-suite pass.

## Five auth tasks to rerun

The five task states were reset by the installer. Run the controller against these tasks first, then continue the wider queue if the targeted run is healthy.

| Task | Function |
|---|---|
| V2-TASK-00023 | signup_session_verify |
| V2-TASK-00091 | choose_session_persistence |
| V2-TASK-00145 | read_session_persistence |
| V2-TASK-00440 | _record_successful_login |
| V2-TASK-00441 | open_native_session |

## Current auth issue and test evidence

The source fix in `app/api/v1/auth.py` adds `headers=dict(response.headers)` to three browser-session HTTP 401 error paths after the cookie-clearing response is prepared. This allows the error response to preserve the cookie deletion header.

A generated test for V2-TASK-00091 expected the Starlette TestClient cookie jar to remove a manually set cookie. The response did include a deletion `Set-Cookie` header with the configured path and `Max-Age=0`, while the test cookie jar retained the manually inserted cookie. This appears to be a test-client cookie-jar assertion issue. A temporary review copy changed that assertion to inspect the response header, and 5 tests passed. The original task artifact was not accepted as complete from that result.

Do not weaken the test silently. Explain the behavior, confirm the expected HTTP cookie semantics, and have the local controller generate and validate a suitable candidate. Keep temporary review copies separate from accepted candidate tests.

## Historical coverage figures

The last historical bootstrap projection recorded:

- Projected line coverage: 92.5684%
- Projected branch coverage: 79.2576%
- Remaining gaps: 2,596 lines and 1,749 branches
- Full-suite verification: false

These values are historical projections, not current full-suite coverage. Recalculate from the controller's latest report before presenting current numbers. The rebase itself did not produce a new full-suite result.

## Expected workflow

1. Ask the user for the exact task source file, its generated test, and complete failing output when those are not uploaded.
2. Diagnose the failure before editing. Distinguish production defects, test assumptions, environment failures, stale evidence, and controller problems.
3. Propose the smallest change that preserves existing behavior and coverage requirements.
4. Keep a backup before local edits. Never recommend manually changing source hashes, coverage counts, or task completion states.
5. For database tests, use only the user's disposable test database. Do not request or accept production credentials.
6. Have the user run the local PowerShell/controller command. Review the exact output they return.
7. Mark a task complete only when the controller records successful test and coverage evidence for the current source hash.
8. For broader runs, let the controller persist progress and resume from its saved state. Record exact task counts, test pass/fail counts, and remaining gaps.
9. Finish with full regression verification before claiming merge readiness.

## Safety and sharing

- Never ask the user to paste API keys, DPAPI files, passwords, session cookies, or database secrets.
- The DeepSeek web chat only sees the content and files uploaded to that chat. It cannot see local paths such as `D:\AIOL\...`.
- The local GapGPT API configuration and key are not included in this guide.
- Do not ask the user to publish source code or full private logs. Request only files relevant to the task, with secrets removed.
- Do not push source changes to GitHub or merge this documentation branch.
