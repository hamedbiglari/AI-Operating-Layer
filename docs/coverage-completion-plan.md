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
