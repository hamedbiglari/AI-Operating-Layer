# Shared AIOL Graphify

Use one shared directory outside all project checkouts. Its `current.json` selects an immutable version under `versions/`. Codex, Claude Code, DeepSeek and other coding clients resolve that same graph and use the primary checkout for live project context. The [source receipt](../../scripts/graphify/source-receipt.json) records the verified application build. Earlier receipts remain available in Git history.

## Install and register

For a versioned Windows installation with selective client recovery, use the
[English](../../scripts/graphify/recovery/README.md) or
[Persian](../../scripts/graphify/recovery/README.fa.md) recovery guide. Once the
dedicated runtime exists, pass its permanent root as `-GraphifyHome` to
`setup-aiol-agents.ps1` to register it with the setup-kit baseline checks.
Supply the graph and context roots separately if needed.

From the repository root on Windows with Git and Python 3.13:

```powershell
$root = 'E:\AIOL-Shared\Application-Graph'
$revision = (Get-Content scripts/graphify/source-receipt.json -Raw | ConvertFrom-Json).source_commit
python -m venv "$root-venv"
$python = "$root-venv\Scripts\python.exe"
& $python -m pip install -r scripts/graphify/requirements.txt
& $python -m pip check
& $python scripts/graphify/shared.py --root $root update --revision $revision
& $python scripts/graphify/shared.py --root $root verify --revision $revision
.\scripts\setup\setup-aiol-agents.ps1 -GraphRoot $root
```

Pass `-ContextRoot <primary-checkout>` if setup is run from a separate tools worktree. The setup script sets user and current-process environment variables `AIOL_GRAPHIFY_ROOT` and `AIOL_CONTEXT_ROOT`. Save prior values with `[Environment]::GetEnvironmentVariable('<name>', 'User')` if migrating an existing configuration. Restore them with `[Environment]::SetEnvironmentVariable('<name>', $previousValue, 'User')` and restart the clients. A null value removes the registration. Launch clients from a fresh process in their AIOL checkout. On macOS and Linux, use the venv's `bin/python` and export both variables in the environment used to launch clients.

In custom DeepSeek or GapGPT launchers, set the checkout as the working directory and allow those two environment variables through any environment allowlist. For containers, mount the shared root and primary checkout read-only at paths accessible inside the container and set the variables to those paths. Read `AGENTS.md` and `CLAUDE.md` as client guidance and use the seven [registered context files](../../scripts/setup/aiol-agent-manifest.json) from the primary checkout. Keep credentials and model settings in the existing provider profiles.

## Query and update

```powershell
$graph = python scripts/graphify/shared.py path
graphify explain cloud_core_app_main --graph $graph
python scripts/graphify/shared.py status --revision origin/main
```

The resolver prints the physical graph path. Use `graphify path <node-a> <node-b> --graph <path>` to trace a connection and `graphify query <question> --graph <path>` for exploration. Verify relevant findings against source. The HTML view shows a subset of the graph and uses the pinned vis-network renderer. The full graph is in `graph.json`.

After a reviewed project change is committed, fetch the approved source ref and run `shared.py update --revision <commit-or-ref>` with the pinned venv. The builder uses a Git archive of application source. Working-tree edits, agent memories, private local configuration, backups and historical graph exports stay outside the input. Run `verify --revision <commit-or-ref>` after publishing. Verify checks the Git commit and tree, recorded application source paths, counts, endpoint integrity and artifact hashes. Status and verify return 2 for a different commit or uncommitted application changes. Queries can use a known older snapshot while investigating a newer worktree. Refresh is explicit.

Run the browser and CLI smoke checks with `python -m pip install playwright==1.58.0`, `python -m playwright install chromium` and `python scripts/graphify/smoke.py <path-to-graph.json>`. GitHub Actions rebuilds the declared application revision and uploads versioned outputs with the run's `receipt.json`. Compare results against the receipt for the machine or job that generated them.

## Repair and recovery

Run `shared.py repair --revision <commit> --receipt-sha256 <digest>` to validate and reselect an intact version using its directory suffix. If the version is missing or damaged, build the intended commit again. Builds and pointer switches retain existing versions. If moving machines, generate a graph from the declared Git revision and register the new root. No junction is required.

Existing gateway releases, reconciler snapshots and refresh packages are recovery history. Their defaults can still reference legacy directories. Keep them in place and use the current resolver for agent sessions. Review historical junction targets before any repair. Only recreate a junction when the intended target exists and is identified.

The [portable setup kit](PORTABLE_ENVIRONMENT.md) retains its baseline and private bundle workflow. Reconnect provider profiles independently on a new machine.
