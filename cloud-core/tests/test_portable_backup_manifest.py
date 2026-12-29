"""§29-31: portable backup manifest, verification and isolated restore."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "portable" / "aiol_backup.py"
_spec = importlib.util.spec_from_file_location("aiol_backup", _SCRIPT)
aiol_backup = importlib.util.module_from_spec(_spec)
sys.modules["aiol_backup"] = aiol_backup
_spec.loader.exec_module(aiol_backup)


def _fake_project(root: Path) -> dict[str, list[str]]:
    (root / "cloud-core" / "app").mkdir(parents=True)
    (root / "cloud-core" / "app" / "main.py").write_text("print('app')\n", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "readme.md").write_text("# docs\n", encoding="utf-8")
    (root / "graphify-repository-wide" / "graphify-out").mkdir(parents=True)
    (root / "graphify-repository-wide" / "graphify-out" / "graph.json").write_text("{}", encoding="utf-8")
    graph_metadata = root / "graphify-repository-wide" / "graphify-out" / "metadata"
    graph_metadata.mkdir()
    (graph_metadata / "source.json").write_text('{"files": 1}', encoding="utf-8")
    (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (root / "cloud-core" / ".env.production").write_text("SECRET=2\n", encoding="utf-8")
    (root / "cloud-core" / "app" / "server.pem").write_text("PRIVATE", encoding="utf-8")
    return {
        "source_code": ["cloud-core/app/**/*.py"],
        "development_environment": ["docs/readme.md"],
        "graphify_artifacts": ["graphify-repository-wide/graphify-out/**"],
    }


def test_create_verify_restore_roundtrip(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    categories = _fake_project(root)
    dump = tmp_path / "aiol.sql"
    dump.write_text("-- logical dump\n", encoding="utf-8")
    out = tmp_path / "backup"

    result = aiol_backup.create_backup(
        root, out, categories=categories, database_dump=dump,
        configuration_versions={"alembic_head": "0113_knowledge_gap_details"},
        coverage_controller_checkpoint={"included": True, "path": "C:/cc"},
        graph_artifact_versions={"graph_json": "v1"},
        required_software_versions={"python": "3.13", "node": "24"},
    )
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["backup_id"].startswith("aiol-backup-")
    assert manifest["created_at"]
    assert "commit" in manifest["repository"] and "branch" in manifest["repository"]
    paths = {item["path"] for item in manifest["included_files"]}
    assert "cloud-core/app/main.py" in paths
    assert "graphify-repository-wide/graphify-out/graph.json" in paths
    assert "graphify-repository-wide/graphify-out/metadata/source.json" in paths
    # Secrets are never included.
    assert ".env" not in paths and "cloud-core/.env.production" not in paths
    assert "cloud-core/app/server.pem" not in paths
    assert manifest["database_backup"]["included"] is True
    assert manifest["database_backup"]["mechanism"] == "pg_dump logical"
    assert manifest["configuration_versions"]["alembic_head"] == "0113_knowledge_gap_details"
    assert manifest["coverage_controller_checkpoint"]["included"] is True
    assert manifest["graph_artifact_versions"]["graph_json"] == "v1"
    assert manifest["required_software_versions"]["python"] == "3.13"
    assert manifest["restoration_instructions"] and manifest["known_limitations"]
    assert manifest["checksums"]["archives"]
    assert (out / "manifest.sha256").is_file()

    report = aiol_backup.verify_backup(out)
    assert report["ok"] is True and report["problems"] == []

    target = tmp_path / "restore-isolated"
    summary = aiol_backup.restore_backup(out, target)
    assert summary["restored_files"] == 4
    assert summary["database_dump_restored"] is True
    assert (target / "cloud-core" / "app" / "main.py").read_text(encoding="utf-8") == "print('app')\n"
    assert (target / "graphify-repository-wide" / "graphify-out" / "graph.json").is_file()
    assert (target / "graphify-repository-wide" / "graphify-out" / "metadata" / "source.json").read_text(
        encoding="utf-8"
    ) == '{"files": 1}'
    # The source project is untouched by the restore.
    assert (root / "cloud-core" / "app" / "main.py").read_text(encoding="utf-8") == "print('app')\n"


def test_verify_detects_tampered_archive(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _fake_project(root)
    out = tmp_path / "backup"
    aiol_backup.create_backup(root, out, categories={"source_code": ["cloud-core/app/**/*.py"]})
    archive = out / "categories" / "source_code.zip"
    archive.write_bytes(archive.read_bytes() + b"tamper")
    report = aiol_backup.verify_backup(out)
    assert report["ok"] is False
    assert any("archive checksum mismatch" in problem for problem in report["problems"])
    with pytest.raises(ValueError):
        aiol_backup.restore_backup(out, tmp_path / "restore")


def test_restore_refuses_non_empty_target(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _fake_project(root)
    out = tmp_path / "backup"
    aiol_backup.create_backup(root, out, categories={"source_code": ["cloud-core/app/**/*.py"]})
    target = tmp_path / "not-empty"
    target.mkdir()
    (target / "existing.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        aiol_backup.restore_backup(out, target)


def test_backup_id_is_versioned_and_manifest_checksum_guards_edits(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _fake_project(root)
    out = tmp_path / "backup"
    aiol_backup.create_backup(root, out, categories={"source_code": ["cloud-core/app/**/*.py"]})
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["backup_id"] = "tampered"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    report = aiol_backup.verify_backup(out)
    assert report["ok"] is False
    assert any("manifest.json checksum" in problem for problem in report["problems"])
