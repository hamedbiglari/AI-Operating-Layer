# AIOL comprehensive coverage completion plan

Status: OPEN — not ready for merge. Baseline evidence: commit 44c2652, backend run 53125407452, client run 53125407510, WordPress run 53125407531. Correction commit 09aca718 is awaiting full CI verification.

## Baseline (not acceptance)
- Python statements: 38,718/39,079; 361 missing in failed run. Previous verified branch baseline: 9,514/9,852.
- JavaScript combined Node/Chromium: lines 1,095/3,255; statements 1,289/5,919; functions 215/1,112; branches 658/3,239. Inline inventory is not yet fully measured.
- PHP previous partial inventory: 10/26 production files loaded, 286/797 lines, 274/851 edges. Latest Xdebug artifact exists; recompute full denominator.
- Rust: 9 tests passed; Linux LLVM coverage artifact generated; exact totals and platform-specific coverage pending.

## Execution workstreams
1. Inventory all tracked first-party executable production code and entry points, including inline scripts, migrations, shell/PowerShell, native/platform-specific code and deployment automation. Record file, language, executable units, test mechanism, evidence and owner/workstream. Separate generated/vendor/test code transparently; never silently exclude production code.
2. Python: derive missing statements and branch arcs from hosted artifacts; add meaningful behavioral tests in small batches, including validation, authorization, failures, rollback and concurrency. Verify the internal-link regression and preserve API contracts.
3. JavaScript: reconcile static and inline entry-point inventory with combined coverage; instrument all first-party scripts with stable source mapping, include unexecuted code in denominators, exercise UI state, API errors, events, accessibility and platform bridges with Node and real browser tests.
4. PHP: merge Xdebug results across tests and real WordPress/WooCommerce integration; inventory all production files including unloaded ones; test hooks, authorization, rendering, sync, error handling and branches. Publish exact lines, branches/edges and function metrics where supported.
5. Rust: publish LLVM line/function/region metrics and branch metrics where supported; test platform-independent logic and platform-specific paths on appropriate Windows, macOS, Linux and mobile targets. Unsupported metrics must be explicitly unresolved, not reported as 100%.
6. Other executable code: use appropriate test and coverage mechanisms for migrations, shell, PowerShell and deployment scripts; verify upgrade/downgrade and failure recovery in isolated hosted environments. Track unsupported measurements as blockers.
7. Each batch: record commit, run/job links, exact denominators, covered/uncovered counts, tests passed/failed/skipped, warnings, inventory changes and remaining work. Do not sum incompatible language metrics into a misleading global percentage. Maintain a durable gap ledger and resume cursor. Coordinate parallel changes to avoid overwriting concurrent work.
8. Acceptance: full inventory reconciled; 100% of applicable measured production statements/lines/functions/branches/regions per language; zero failures, unexpected skips and warnings; no threshold reduction, suppression, artificial execution, weakened assertions or coverage exclusions to manufacture success. Report infrastructure warnings separately and resolve actionable causes. No merge while any required metric is unknown or below target. Add permanent strict hosted gates, verify fresh full CI, refresh Graphify and obtain owner approval before merge.

GitHub-hosted CI is authoritative. Do not restart retired local Coverage Controller or depend on local Docker. Preserve existing provider settings and project data. This plan does not claim implementation or acceptance.

## Resume checkpoint at 25dda0b

The clean isolated coverage checkout was fast-forwarded from 44c2652 to 25dda0b. The current branch adds internal-link validation before persistence and behavioral tests for ingestion, publication identifiers and reference consistency.

- [Backend CI](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53161918322): deployment stack passed. Backend test and branch jobs were still running at the initial check.
- [Client CI](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53161918398): shared UI unit tests, live Chromium, Rust tests and combined JavaScript coverage passed. Combined JavaScript and Linux Rust coverage artifacts were available. Package and platform jobs require a terminal check.
- [WordPress CI](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53161918370): test and Xdebug jobs passed. An Xdebug artifact is available. Full denominators and real WordPress/WooCommerce integration still require evidence.

The inventory script emits a row for every tracked path in the checkout. Its language values are candidate classifications and each row remains pending review. Reconcile those paths against executable entry points and hosted evidence before using the inventory to enforce a gate. Null classifications require review too, particularly configuration, generated wrappers and extensionless files.

## Phase 2 resume after local checkout loss

The local execution ledger ended at 389acb1 with an uncommitted password recovery batch. Both earlier temporary checkouts were absent, so work resumed in a fresh isolated clone at the verified branch head. The main project worktree had unrelated changes.

- e36fcbe passed Backend and WordPress CI. Its PR client run failed and the macOS coverage retry was cancelled. The equivalent client push job passed. [PR client run](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53168588218)
- 6eb9cf1 passed Backend and WordPress CI. Its PR client run failed. [Backend run](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53171430648)
- 389acb1 passed client and WordPress CI, including Windows, Linux and macOS Rust coverage. Backend completed with 7,105 tests and five subtests passed and four failures caused by two tests expecting an obsolete error envelope. Branch artifact counters were 38,776 of 39,104 statements and 9,564 of 9,854 branches, with 198 excluded line entries. [Backend run](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53171736080) [Client run](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53171736048)
- aceb1ff now checks the complete canonical envelope, including error code, message and request-ID header consistency. PostgreSQL rerun results are pending. [Backend run](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53188162172)
- Password recovery now checks rejection of unusable public URLs and persistence of the earlier link after replacement delivery fails. Local syntax and diff checks passed. PostgreSQL runtime verification remains pending.
- Reconciliation at 389acb1 found 1,275 tracked Python files, 410 measured paths and 865 paths outside the backend coverage artifact. The latter include 712 paths under tests, 123 under migrations, and two under app/models/_draft_billing_not_wired. The remaining paths include tools, setup and deployment surfaces. Review these paths and the excluded line entries before closing Python measurement scope.

Docker Desktop's Linux engine pipe was unavailable and the Ubuntu WSL launch returned WSAEOPNOTSUPP. Database-dependent checks use the hosted disposable PostgreSQL service until local isolation can be verified.


## PR 31 checkpoint after d650e12

- Work continues on `fix/coverage-100-zero-warnings` in an isolated clone. Use the branch tip and workflow artifacts for newer evidence. The original dirty working tree is separate.
- [aceb1ff client](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53188162110) and [dd63c09 client](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53188538708) had unassigned iOS and macOS coverage jobs respectively. Both job annotations cite hosted runner capacity. Each counterpart ran successfully on the other commit. Neither incomplete run is a passing gate.
- dd63c09 combined JavaScript covered 1,095/3,255 lines, 1,289/5,919 statements, 215/1,112 functions and 658/3,239 branches. Inline inventory still lists 85 entries outside those counters. Rust on Linux covered 167/301 lines, 27/61 functions and 240/397 regions. Windows covered 172/306, 27/61 and 242/401 respectively. Stable LLVM export supplied no branch denominator.
- [dd63c09 standalone PHP](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53188538736) covered 305/817 executable lines, 37/119 function entries, 294/658 basic blocks and 288/872 outgoing edges across 11 loaded production files. Another 17 non-test PHP paths were unloaded. These totals include only Xdebug-reported units. Dead line identifiers remain in the report for review.
- [33e65e8 backend](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53189721162) adds reset replay, promotional credit conflict, model eligibility, lease recovery and long-duration ETA regressions. Local focused pytest ran 22 passing cases and one database-dependent skip. Hosted PostgreSQL results are pending at this checkpoint.
- [d650e12 backend](https://github.com/hamedbiglari/AI-Operating-Layer/actions/runs/53190338001) adds schema comparison and branch counters to the disposable migration round trip. The scope tool classified all 865 historical paths outside backend measurement, including 712 backend test files, 122 migration revisions, one Alembic environment, two billing drafts and 28 other files. Reproduce with `python scripts/coverage/python_scope.py cloud-core/coverage.json python-scope.json` and optionally `--migrations cloud-core/migration-coverage.json`. Compilation checks syntax only. Operational scripts require separate behavioral evidence.
- The next batch adds real WordPress and WooCommerce coverage with disposable MySQL, checks uninstall cleanup and verifies scheduled email eligibility, processing transaction rollback and attachment locking. Windows PHP 8.3 ran all 242 standalone assertions and linted 41 plugin PHP files. Targeted local pytest passed 10 cases and collected 37 across the three changed modules. Confirm integration, migration and backend results from Actions before crediting any new coverage.
