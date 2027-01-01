# AIOL Portable Environment, Backup and Restore (master prompt sections 29-31)

This document describes how to move the AIOL development environment to another
authorized Windows computer and how to create, verify and restore versioned backups.
It complements the agent-tooling kit in `scripts/setup/` (manifest, lock, installer).

To register one shared application graph and project context for coding clients, follow the [Graphify setup and repair commands](GRAPHIFY.md).

## What the portable environment preserves

- Source code and required Git history (repository or `git bundle`).
- Project documentation and dependency definitions (`requirements*.txt`, `package*.json`).
- Environment configuration **templates** (`.env.example`); never real secrets.
- Docker configuration and versioned database migrations (`cloud-core/migrations`).
- Database backups produced with a supported logical dump (`pg_dump`), never a copied data directory.
- Authorized source archives, scientific publication integrity records (in the database).
- Graphify configurations and required graph artifacts.
- Coverage Controller state and checkpoints (recorded by path; never modified by this tool).
- Test infrastructure, test evidence, development scripts, packaging scripts.
- Codex / Claude Code / OpenCode / provider configuration **templates**.
- Build and recovery instructions.

## Backup tooling

`scripts/portable/aiol_backup.py` (Python standard library only, runs before dependencies are installed):

```powershell
# Create a versioned backup (manifest + category archives + SHA-256 checksums)
python scripts/portable/aiol_backup.py create --root . --output C:\AIOL-Backups\2026-12-25

# Verify manifest, archive and per-file checksums
python scripts/portable/aiol_backup.py verify --backup C:\AIOL-Backups\2026-12-25

# Restore into an isolated EMPTY directory (never the active project)
python scripts/portable/aiol_backup.py restore --backup C:\AIOL-Backups\2026-12-25 --target C:\AIOL-Restore-Check
```

PowerShell wrappers: `New-AiolBackup.ps1`, `Verify-AiolBackup.ps1`, `Restore-AiolBackup.ps1`.

### Backup categories (section 31)

`source_code`, `development_environment`, `database`, `research_sources`,
`publication_integrity_records`, `coverage_controller_state`, `test_evidence`,
`graphify_artifacts`, `release_artifacts`.

`database`, `research_sources` and `publication_integrity_records` live in PostgreSQL and
travel with the database logical dump; the manifest records `database_backup.mechanism` and
its SHA-256. Pass `--database-dump <file>` to include a `pg_dump` output.

### Manifest fields

`backup_id`, `created_at`, `repository` (root, commit, branch), `categories`,
`included_files` (path, category, size, sha256), `database_backup`,
`configuration_versions`, `coverage_controller_checkpoint`, `graph_artifact_versions`,
`checksums`, `required_software_versions`, `restoration_instructions`, `known_limitations`,
`excluded_secret_patterns`.

A backup is **not** considered verified just because the archive was created: run `verify`
and a restore into an isolated directory. Secret files (`.env`, `*.pem`, `*.key`,
`*credentials*.json`, `auth.json`, ...) are excluded by design and must be restored
separately from a private vault.

## Reconstruction on another Windows computer (section 30)

1. **Prerequisite verification** - Git, Python 3.13, Node.js LTS, Docker Desktop (where needed),
   Codex CLI; run `scripts/setup/setup-aiol-agents.ps1` (audit mode) and compare with the lock.
2. **Repository restoration** - clone the repository (or apply a `git bundle`).
3. **Dependency installation** - `pip install -r cloud-core/requirements.txt`, `npm ci` in each app.
4. **Docker service preparation** - `docker compose up -d` (disposable PostgreSQL where required).
5. **Database restoration** - `pg_restore`/`psql` the logical dump into a NEW database.
6. **Migration verification** - `alembic upgrade head`; compare with `configuration_versions.alembic_head`.
7. **Secure credential configuration** - copy `.env.example` templates and fill secrets from the vault.
8. **Coverage Controller restoration** - restore its state/checkpoints from the backup category.
9. **Graphify environment restoration** - restore `graphify-repository-wide/graphify-out/` and configs.
10. **Development tool configuration** - restore agent config templates; verify hook trust in the CLI.
11. **Health verification** - run the health endpoint and `-VerifyBaseline`.
12. **Targeted restoration tests** - run `python scripts/portable/aiol_backup.py verify` and a
    restore into an isolated directory; record the result.

Use portable paths and configurable root directories; avoid hard-coded usernames or drive
letters. Scripts target Windows PowerShell 5.1+ (no PowerShell 7-only syntax).

## Safety rules

- Never copy an active PostgreSQL data directory as a backup.
- Never restore over the active project or a running Coverage Controller.
- Never store plaintext secrets in portable packages.
- Keep `docs/ai-context/COVERAGE_CONTROLLER_LOCATION.md` current so its state can be located.