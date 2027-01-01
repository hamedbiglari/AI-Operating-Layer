---
name: aiol-shared-graphify
description: Resolve the registered AIOL application graph and the shared project context before architecture queries.
---

Read AGENTS.md, CLAUDE.md and docs/ai-context/PROJECT_CURSOR.md from AIOL_CONTEXT_ROOT. Use the same checkout for AIOL_MEMORY.md, DEBT_REGISTER.md, ACTIVE_TASK.md and docs/DECISIONS.md.

Run python scripts/graphify/shared.py path from the primary checkout or use the recovery client's Check mode. Pass the returned file to graphify explain, graphify path, or graphify query with --graph. Verify findings against the source and tests. Refresh only from an explicitly approved Git revision.
