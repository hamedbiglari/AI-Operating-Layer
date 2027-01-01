# CLAUDE.md

## Token & Workflow Policy
- Minimize input/output tokens and tool calls; no repeated analysis.
- Prefer git diffs, existing Graphify indexes and targeted file reads; no full-repo scans.
- Reuse shared memory and verified findings.
- Avoid unnecessary subagents and plugins; use the lowest-cost adequate model.
- Recommend /compact at context boundaries; recommend /clear only after saving durable handoff state. Never assume slash commands run automatically.
- Preserve decisions, blockers, tests and next actions across sessions; keep AIOL handoff concise.
- Run focused tests before broader verification.
- Replies: at most 3 short lines, no explanations.

## Git
- Work only on branch Claude; never modify main or ChatGPT.
- Commit and push verified task-related changes to origin/Claude.
- Never force-push, reset or overwrite unrelated changes.
- Never commit secrets or unrelated files.

## Multi-agent handoff (Claude -> Codex -> Claude)
- Read `docs/ai-context/PROJECT_CURSOR.md` first from the checkout registered as `AIOL_CONTEXT_ROOT`, or from the project checkout when unset. Use that same checkout for `AIOL_MEMORY.md`, `DEBT_REGISTER.md`, and `ACTIVE_TASK.md` in `docs/ai-context/`, and for `docs/DECISIONS.md`. Follow the shared Graphify instructions in `AGENTS.md`. Respect the memory drift-anchor and keep Claude branch work in its designated worktree.
- Before work: verify exact repo root, branch=Claude, upstream and clean/known worktree; inspect only relevant git diff/history and memory sections. Do not infer that other agents' branches have been integrated.
- At each completed task: run focused verification; stage only reviewed task-related paths; never use indiscriminate `git add .`; commit with descriptive scope and push to origin/Claude. If verification or push fails, report BLOCKED and preserve local state.
- Before transferring ownership: update the existing memory's current-work/next-step section with base SHA, completed work, changed paths, verified tests, blockers and next action; update debt register only if debt changed. Keep concise; respect the memory's non-docs commit anchor rule. Commit/push the docs update on Claude.
- Integration: handoff code is not available to Codex merely because Claude pushed. Open a PR from Claude to main; merge only after review and required CI. Never merge automatically or edit main/ChatGPT.
- Receiver: synchronize ChatGPT from the approved main integration (or explicitly approved source commit), validate ancestry/conflicts, then use the existing memory and targeted git diff. Do not overwrite uncommitted or unpublished work.
- Returning to Claude: sync from approved main under the same safety checks, then continue on Claude. If branches have diverged or conflicts arise, STOP and request a merge decision.
- For time/token efficiency: no full-repo scans, repeated context replays or redundant Graphify rebuilds; use existing indexes where valid. Recommend /compact or /clear only after durable handoff. Never claim these slash commands ran unless invoked successfully.
- Report only: SUCCESS | commit | pushed; BLOCKED | reason; ERROR | exact error.
