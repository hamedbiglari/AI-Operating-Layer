# AIOL Codex guidance

## Context and preservation
- Load only task-relevant skills and governance; preserve owner decisions, ADRs, working-tree changes, and generated-file rules.
- For shared context, use the checkout registered as `AIOL_CONTEXT_ROOT` when set. Check the current worktree separately for branch-specific changes. For current cross-agent progress, read `docs/ai-context/PROJECT_CURSOR.md` first; treat dated handoffs and phase snapshots as historical unless reverified.
- Consult `docs/ai-context/AIOL_MEMORY.md`, `docs/ai-context/DEBT_REGISTER.md`, `docs/DECISIONS.md`, and `docs/ai-context/ACTIVE_TASK.md` when relevant. Do not assume an absent document exists.
- Start from supplied candidates or exact symbols; expand only for an evidence gap, and reuse unchanged reads and searches.

## Command output hygiene
- Byte-cap any command with unknown or large output before it enters the conversation.
- Default: `COMMAND 2>&1 | head -c 4000`. Use summary flags first (`--quiet`, `-q`). Use `rg -l`/`grep -l` over content.
- Exclude VCS, `node_modules/`, `.venv/`, `__pycache__/`, build/coverage/generated outputs, and local databases from broad scans unless in scope. Inspect `migrations/` and `ui-test-harness/` only when required; access Graphify artifacts through the configured graph or exact paths.

## Validation and polling
- Run the smallest relevant checks; expand for scope, risk, or failure. Report the command, original exit status, and actionable stderr; preserve the disposable-database rule below.
- On Windows PowerShell 5.1, let tests finish before filtering saved output; never truncate live tests through a pipeline, and preserve `$LASTEXITCODE`.
- Poll jobs with waits of at most 60 seconds, capped output, and an explicit timeout or terminal condition; avoid busy loops and unchanged status dumps.

## Graphify usage
- For complex repository tasks, resolve the shared graph with `python scripts/graphify/shared.py path`, then pass its result to the `--graph` option on each Graphify explain, path or query command. See [Graphify setup](docs/portable/GRAPHIFY.md).
- Order: `graphify explain "<Symbol>"` → `graphify path "<A>" "<B>"` → `graphify query "<question>"` only when the first two don't answer.
- Verify against source and tests. Graph presence is not currency. Never auto-rebuild. On failure, fall back to targeted `rg` with the byte cap above.

## Skill and model routing
- Installed skills (`aiol-code-review`, `aiol-security-regression`, `aiol-systematic-debugging`, `aiol-session-handoff`) auto-trigger from their descriptions; do not pre-empt with a substitute workflow.
- Every new user message: run `agent-auto-router/skills/agent-auto-router/scripts/aar.ps1 run "<task>" -Profile standard` first. `safe` = read-only, `standard` = adaptive. Preview only: add `-DryRun`.
- Setup-kit maintenance: when adding/changing a tool, skill, plugin, MCP, or agent setting, update `scripts/setup/aiol-agent-manifest.json` first, bump `kit_version`, update its installer handler if needed, capture a fresh baseline with `scripts/setup/setup-aiol-agents.ps1 -CaptureBaseline`, export a new private bundle if skill/router contents changed, and verify it with `-VerifyBaseline`. Do not put credentials, auth state, session databases, or personal machine paths in the kit.

## Security and evidence
- F-1 invariant: chat-derived data stays owner-private. Preserve tenant isolation and shared non-chat visibility.
- Distinguish FACT, INFERENCE, UNKNOWN. Implementation is not runtime verification.

## Git and database safety
- No commit, push, reset, stash, revert, or discard without explicit owner authorization. Narrow exception: `git stash` is permitted only for the fail-before proof in `AIOL_MEMORY.md` rule 5, on the working tree only, never on pushed commits.
- Verify the database is disposable before database-mutating tests; `aiol_postgres` is NOT disposable — use a throwaway container.
