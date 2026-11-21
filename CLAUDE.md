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
