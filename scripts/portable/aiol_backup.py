"""AIOL portable backup, manifest and isolated restore (master prompt sections 29-31).

A backup is a versioned manifest plus category archives with SHA-256 checksums.
A database is only backed up through a supported logical dump (pg_dump), never by
copying an active data directory. Restores always verify checksums first and refuse
to write into a non-empty target unless explicitly forced.

This module is deliberately dependency-free (Python standard library only) so it can
run on a fresh Windows machine before any project dependencies are installed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
MANIFEST_HASH_NAME = "manifest.sha256"

EXCLUDED_DIRECTORIES = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "target", "dist", "build", "coverage",
    ".next", ".turbo", "htmlcov",
}
EXCLUDED_FILE_NAMES = {".coverage", "failure-repeat.log"}
SECRET_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.pfx", "*.p12", "*credentials*.json",
    "auth.json", "id_rsa", "id_ed25519", "*.keystore", "*.jks",
)

# Categories required by section 31.
BACKUP_CATEGORIES = (
    "source_code",
    "development_environment",
    "database",
    "research_sources",
    "publication_integrity_records",
    "coverage_controller_state",
    "test_evidence",
    "graphify_artifacts",
    "release_artifacts",
)

# Default file globs (relative to the repository root) for the file-backed categories.
DEFAULT_CATEGORY_PATTERNS: dict[str, list[str]] = {
    "source_code": [
        "cloud-core/app/**/*.py", "cloud-core/tests/**/*.py", "cloud-core/migrations/**/*.py",
        "cloud-core/requirements*.txt", "cloud-core/alembic.ini",
        "frontend/src/**", "frontend/package.json", "website/**", "apps/**/src/**",
        "apps/**/package.json", "tools/**", "scripts/**", "wordpress-plugin/**",
    ],
    "development_environment": [
        "docker-compose*.yml", "docker-compose*.yaml", ".env.example", "**/.env.example",
        "docs/development.md", "docs/ai-context/NEW_LAPTOP_SETUP.md",
        "docs/ai-context/START_HERE_NEW_LAPTOP_FA.md",
        "scripts/setup/aiol-agent-manifest.json", "scripts/setup/aiol-agent-lock.json",
        "scripts/setup/setup-aiol-agents.ps1",
    ],
    "database": [],
    "research_sources": [],
    "publication_integrity_records": [
        "cloud-core/app/models/publication_integrity.py",
        "cloud-core/app/services/publication_integrity_service.py",
        "cloud-core/migrations/versions/0106_publication_integrity.py",
    ],
    "coverage_controller_state": [
        "docs/ai-context/COVERAGE_CONTROLLER_LOCATION.md",
    ],
    "test_evidence": [
        "docs/ai-context/MASTER_PROMPT_47_IMPLEMENTATION_REPORT.md",
        "docs/ai-context/implementation-task-queue.json",
        "docs/ai-context/IMPLEMENTATION_CHANGE_MANIFEST.md",
    ],
    "graphify_artifacts": ["graphify-repository-wide/graphify-out/**"],
    "release_artifacts": [
        "apps/windows/src-tauri/target/release/bundle/**",
        "apps/android/**/build/outputs/**",
    ],
}

RESTORATION_INSTRUCTIONS = [
    "1. Verify prerequisites (Git, Python, Node.js, Docker Desktop where required).",
    "2. Verify the backup: python scripts/portable/aiol_backup.py verify --backup <backup-dir>.",
    "3. Restore into an isolated empty directory: python scripts/portable/aiol_backup.py restore --backup <backup-dir> --target <empty-dir>.",
    "4. Restore the database from the logical dump with pg_restore/psql into a NEW database, never over a live one.",
    "5. Run alembic upgrade head and verify the migration head matches configuration_versions.alembic_head.",
    "6. Configure credentials separately (templates only; no secrets are stored in the backup).",
    "7. Restore Coverage Controller state and Graphify artifacts from their categories.",
    "8. Run targeted restoration tests and record the result.",
]

KNOWN_LIMITATIONS = [
    "Secrets and credentials are never included; they must be restored separately.",
    "Active database data directories are never copied; only logical dumps are supported.",
    "Coverage Controller runtime processes are not stopped or modified by this tool.",
    "Git history is preserved by the repository itself or a git bundle, not by file archives.",
]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_secret(relative_path: str) -> bool:
    name = Path(relative_path).name.lower()
    for pattern in SECRET_PATTERNS:
        if Path(name).match(pattern.lower()):
            return True
    return False


def _is_excluded(relative_path: str) -> bool:
    parts = set(Path(relative_path).parts)
    if parts & EXCLUDED_DIRECTORIES:
        return True
    if Path(relative_path).name in EXCLUDED_FILE_NAMES:
        return True
    return _is_secret(relative_path)


def _git_info(root: Path) -> dict:
    def run(args: list[str]) -> str | None:
        try:
            completed = subprocess.run(
                ["git", *args], cwd=str(root), capture_output=True, text=True, timeout=20,
            )
        except Exception:
            return None
        if completed.returncode != 0:
            return None
        return completed.stdout.strip() or None

    return {
        "commit": run(["rev-parse", "HEAD"]),
        "branch": run(["rev-parse", "--abbrev-ref", "HEAD"]),
    }


def _collect_files(root: Path, patterns: list[str]) -> list[str]:
    found: set[str] = set()
    for pattern in patterns:
        # Python 3.12 returns only directories for a trailing recursive segment.
        if pattern == "**" or pattern.endswith(("/**", "\\**")):
            pattern = f"{pattern}/*"
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            if _is_excluded(relative):
                continue
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                continue
            found.add(relative)
    return sorted(found)


@dataclass
class BackupResult:
    backup_dir: Path
    manifest: dict = field(default_factory=dict)


def create_backup(
    root: Path,
    output_dir: Path,
    *,
    categories: dict[str, list[str]] | None = None,
    database_dump: Path | None = None,
    configuration_versions: dict | None = None,
    coverage_controller_checkpoint: dict | None = None,
    graph_artifact_versions: dict | None = None,
    required_software_versions: dict | None = None,
    now: datetime | None = None,
) -> BackupResult:
    root = Path(root).resolve()
    output_dir = Path(output_dir).resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"Backup output directory is not empty: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    categories = dict(categories or DEFAULT_CATEGORY_PATTERNS)

    timestamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    git = _git_info(root)
    short_commit = (git.get("commit") or "nogit")[:8]
    backup_id = f"aiol-backup-{timestamp.strftime('%Y%m%dT%H%M%SZ')}-{short_commit}"

    included_files: list[dict] = []
    category_summary: dict[str, dict] = {}
    archive_dir = output_dir / "categories"
    archive_dir.mkdir(exist_ok=True)

    for category in BACKUP_CATEGORIES:
        if category == "database":
            continue
        patterns = categories.get(category, [])
        files = _collect_files(root, patterns)
        category_summary[category] = {"files": len(files), "bytes": 0, "archive": None,
                                      "archive_sha256": None}
        if not files:
            continue
        archive_path = archive_dir / f"{category}.zip"
        total_bytes = 0
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for relative in files:
                source = root / relative
                data = source.read_bytes()
                total_bytes += len(data)
                archive.write(source, arcname=relative)
                included_files.append({
                    "path": relative,
                    "category": category,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                })
        category_summary[category] = {
            "files": len(files), "bytes": total_bytes,
            "archive": f"categories/{category}.zip",
            "archive_sha256": _sha256_file(archive_path),
        }

    database_backup: dict = {"included": False, "mechanism": "pg_dump logical", "file": None, "sha256": None}
    if database_dump is not None:
        dump_path = Path(database_dump)
        if not dump_path.is_file():
            raise FileNotFoundError(f"Database dump not found: {dump_path}")
        target = output_dir / "database" / dump_path.name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(dump_path.read_bytes())
        database_backup = {
            "included": True,
            "mechanism": "pg_dump logical",
            "file": f"database/{dump_path.name}",
            "sha256": _sha256_file(target),
            "size": target.stat().st_size,
        }

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "backup_id": backup_id,
        "created_at": timestamp.isoformat(),
        "repository": {"root": str(root), **git},
        "categories": category_summary,
        "included_files": included_files,
        "database_backup": database_backup,
        "configuration_versions": configuration_versions or {},
        "coverage_controller_checkpoint": coverage_controller_checkpoint or {"included": False},
        "graph_artifact_versions": graph_artifact_versions or {},
        "checksums": {
            "archives": {
                name: info["archive_sha256"]
                for name, info in category_summary.items() if info.get("archive_sha256")
            },
            "database": database_backup.get("sha256"),
        },
        "required_software_versions": required_software_versions or {},
        "restoration_instructions": RESTORATION_INSTRUCTIONS,
        "known_limitations": KNOWN_LIMITATIONS,
        "excluded_secret_patterns": list(SECRET_PATTERNS),
    }
    manifest_path = output_dir / MANIFEST_NAME
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / MANIFEST_HASH_NAME).write_text(_sha256_file(manifest_path), encoding="utf-8")
    return BackupResult(backup_dir=output_dir, manifest=manifest)


def load_manifest(backup_dir: Path) -> dict:
    backup_dir = Path(backup_dir)
    manifest_path = backup_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup manifest is missing: {manifest_path}")
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def verify_backup(backup_dir: Path) -> dict:
    """Verify manifest checksum, category archives and per-file checksums."""
    backup_dir = Path(backup_dir)
    manifest = load_manifest(backup_dir)
    problems: list[str] = []
    hash_path = backup_dir / MANIFEST_HASH_NAME
    if not hash_path.is_file():
        problems.append("manifest.sha256 is missing")
    else:
        expected_manifest_hash = hash_path.read_text(encoding="utf-8").strip()
        actual_manifest_hash = _sha256_file(backup_dir / MANIFEST_NAME)
        if expected_manifest_hash != actual_manifest_hash:
            problems.append("manifest.json checksum does not match manifest.sha256")
    for category, info in manifest.get("categories", {}).items():
        archive_rel = info.get("archive")
        if not archive_rel:
            continue
        archive_path = backup_dir / archive_rel
        if not archive_path.is_file():
            problems.append(f"missing archive for {category}: {archive_rel}")
            continue
        if _sha256_file(archive_path) != info.get("archive_sha256"):
            problems.append(f"archive checksum mismatch for {category}")
    database = manifest.get("database_backup") or {}
    if database.get("included"):
        dump_path = backup_dir / database["file"]
        if not dump_path.is_file():
            problems.append("database dump is missing")
        elif _sha256_file(dump_path) != database.get("sha256"):
            problems.append("database dump checksum mismatch")
    # Per-file checksums inside archives.
    expected_files = {(item["category"], item["path"]): item["sha256"]
                      for item in manifest.get("included_files", [])}
    for category, info in manifest.get("categories", {}).items():
        archive_rel = info.get("archive")
        if not archive_rel:
            continue
        archive_path = backup_dir / archive_rel
        if not archive_path.is_file():
            continue
        with zipfile.ZipFile(archive_path) as archive:
            for name in archive.namelist():
                data = archive.read(name)
                expected = expected_files.get((category, name))
                if expected is None:
                    problems.append(f"unexpected file in archive: {name}")
                elif hashlib.sha256(data).hexdigest() != expected:
                    problems.append(f"file checksum mismatch: {name}")
    return {"ok": not problems, "problems": problems, "backup_id": manifest.get("backup_id")}


def restore_backup(backup_dir: Path, target_dir: Path, *, force: bool = False) -> dict:
    """Restore a verified backup into an isolated target directory."""
    backup_dir = Path(backup_dir)
    target_dir = Path(target_dir)
    verification = verify_backup(backup_dir)
    if not verification["ok"]:
        raise ValueError("Backup verification failed: " + "; ".join(verification["problems"]))
    if target_dir.exists() and any(target_dir.iterdir()) and not force:
        raise FileExistsError(
            f"Restore target is not empty: {target_dir}. Use an isolated empty directory."
        )
    target_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(backup_dir)
    restored_files = 0
    for category, info in manifest.get("categories", {}).items():
        archive_rel = info.get("archive")
        if not archive_rel:
            continue
        with zipfile.ZipFile(backup_dir / archive_rel) as archive:
            for name in archive.namelist():
                destination = (target_dir / name).resolve()
                if not str(destination).startswith(str(target_dir.resolve())):
                    raise ValueError(f"Unsafe archive path: {name}")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))
                restored_files += 1
    database = manifest.get("database_backup") or {}
    database_restored = False
    if database.get("included"):
        dump_source = backup_dir / database["file"]
        dump_destination = target_dir / database["file"]
        dump_destination.parent.mkdir(parents=True, exist_ok=True)
        dump_destination.write_bytes(dump_source.read_bytes())
        database_restored = True
    return {
        "backup_id": manifest.get("backup_id"),
        "target": str(target_dir),
        "restored_files": restored_files,
        "database_dump_restored": database_restored,
        "verified": True,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AIOL portable backup/restore tool")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="Create a versioned backup")
    create.add_argument("--root", required=True)
    create.add_argument("--output", required=True)
    create.add_argument("--database-dump", default=None)

    verify = sub.add_parser("verify", help="Verify a backup")
    verify.add_argument("--backup", required=True)

    restore = sub.add_parser("restore", help="Restore a verified backup to an isolated directory")
    restore.add_argument("--backup", required=True)
    restore.add_argument("--target", required=True)
    restore.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "create":
        result = create_backup(
            Path(args.root), Path(args.output),
            database_dump=Path(args.database_dump) if args.database_dump else None,
        )
        print(json.dumps({"backup_id": result.manifest["backup_id"], "output": str(result.backup_dir)}))
        return 0
    if args.command == "verify":
        report = verify_backup(Path(args.backup))
        print(json.dumps(report))
        return 0 if report["ok"] else 1
    if args.command == "restore":
        summary = restore_backup(Path(args.backup), Path(args.target), force=args.force)
        print(json.dumps(summary))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
