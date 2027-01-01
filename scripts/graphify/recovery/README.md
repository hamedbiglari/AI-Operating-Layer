# AIOL Graphify recovery

A recovery version includes the pinned Graphify dependencies, builder, verifier, client templates and registration tool. It regenerates the graph from an approved commit in the AIOL repository. Install Git and Python 3.13 separately. Install the coding clients you intend to use and continue signing in through their existing provider workflows.

From this version's directory or the AIOL checkout, set the destination and checkout paths:

```powershell
$root = 'E:\AIOL-Graphify'
$repo = 'E:\AIOL'
$recover = 'scripts/graphify/recovery/recover.py'
$rev = (Get-Content scripts/graphify/source-receipt.json -Raw | ConvertFrom-Json).source_commit
python $recover detect --root $root
python $recover install --root $root --repo $repo --runtime --clients codex claude
python $recover update --root $root --repo $repo --revision $rev
python $recover verify --root $root --repo $repo --revision $rev
```

Run from a complete AIOL Git checkout containing the approved source commit. Fetch the approved Git ref if needed. Use `--clients auto` for detected clients or list the specific clients to register. Select DeepSeek and GapGPT explicitly when their launchers are custom. Use `--profile <directory> --profile-id isolated` with a separate destination to test without changing your live client profile. Existing nonmatching skill registrations are reported as conflicts. Other client settings are maintained by the clients.

For another recovery release, run `python $recover pack --root $root --version 1.0.2` from the AIOL checkout. Check an extracted kit with `python $recover verify --root $root --package <version-directory>`. `select-kit --root $root --version <version>` validates and selects an existing kit. It saves the previous pointer under `Recovery-Kit/history`. Use the scripts inside the selected version when starting a session. Kit hashes are recorded in SHA256.json and the release pointer binds the manifest hash.

## Launch and configure a client

```powershell
powershell -NoProfile -File scripts/graphify/recovery/client.ps1 -Root $root -Client claude -Mode Check
powershell -NoProfile -File scripts/graphify/recovery/client.ps1 -Root $root -Client codex
```

The launcher loads only the registered Graphify and context environment for the child process. Use `-Executable` and `-ClientArgs` for a custom client. For a PowerShell GapGPT adapter with named parameters, load the registered environment in the caller and invoke the existing adapter with its normal `-WorkDir`, model and prompt arguments. In containers mount the context and graph separately, read-only, and set the two corresponding paths inside the container.

The optional stdio MCP and session-start check templates are in [clients.json](clients.json). Set their kit version and root paths. For Codex, insert the MCP command and arguments under `[mcp_servers.graphify]` in the existing TOML, using a TOML literal string for Windows paths. For Claude Code, use the same command and arguments under `mcpServers.graphify` in the intended user or project config. Back up the config through its normal provider workflow before editing that entry. The templates start the shared graph in stdio mode. A client restart reloads the selected graph after a refresh.

## Backup, repair and rollback

Use `backup --root $root` to save the active graph pointer and any selected profile registration. Backups contain Graphify paths and version metadata. Keep local registrations and backups with the local installation. The verified graph versions and kit versions supply the recovery files.

For a missing skill registration, rerun `repair --root $root --repo $repo --clients claude`. Add `--runtime` to create a missing runtime. If you need to replace a conflicting or damaged existing installation, retain the old directory as a backup and recover into a fresh root. Validate before switching clients over.

Use `rollback --root $root --repo $repo --revision <commit> --receipt <receipt-sha256>` to validate and select an existing graph version. Obtain the two values from a dated pointer backup. You can also rerun `update` for the approved revision. Restore the previous kit separately with `select-kit`.

Provider accounts, passwords, tokens, databases, unrelated preferences and machine-specific profiles stay with their original provider.
