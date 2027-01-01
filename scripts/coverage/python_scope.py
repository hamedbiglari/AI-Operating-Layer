"""Reconcile tracked Python sources with backend and migration coverage.py reports."""

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ROLES = {
    "cloud-core/app/models/_draft_billing_not_wired/": "design-only billing draft",
    "cloud-core/app/": "backend",
    "cloud-core/migrations/versions/": "migration revision",
    "cloud-core/migrations/env.py": "migration environment",
    "cloud-core/tests/": "backend tests and fixtures",
    "cloud-core/scripts/gen_migration_0020.py": "migration generator",
    "cloud-core/scripts/graph_benchmark.py": "benchmark",
    "docs/phase13/sandbox-verification-2026-09-18/sandbox_logic_tests.py": "historical verification",
    "docs/project-closure/e2e/": "closure integration harness",
    "scripts/audit_migration_graph.py": "migration integrity check",
    "scripts/coverage/": "coverage tooling",
    "scripts/coverage-js/": "coverage tooling",
    "scripts/graphify/recovery/": "graph recovery",
    "scripts/graphify/smoke.py": "graph integration tests",
    "scripts/graphify/": "graph build and operations",
    "scripts/portable/aiol_backup.py": "backup and recovery",
    "scripts/test-graphify.py": "graph integration tests",
    "tools/owner-preview/": "preview provisioning and runtime",
    "tools/package-downloads.py": "release packaging",
    "tools/build_llms.py": "website generation",
    "tools/build_site.py": "website generation",
    "tools/check_seo.py": "website validation",
    "tools/configure_site.py": "website configuration",
    "tools/crumbs.py": "website generation",
    "ui-test-harness/e2e/": "browser test fixtures",
}


def classify(path):
    for pattern, role in ROLES.items():
        if path == pattern or (pattern.endswith("/") and path.startswith(pattern)):
            return role
    return "unclassified"


def read_report(report, prefix):
    data = json.loads(report.read_text(encoding="utf-8"))
    if not data["meta"]["branch_coverage"] or not data["files"]:
        raise ValueError(f"Expected nonempty branch coverage in {report}")
    result = {}
    for source, counters in data["files"].items():
        path = source.replace("\\", "/")
        if not path.startswith(prefix + "/") or ".." in path.split("/"):
            raise ValueError(f"Unexpected {prefix} report entry: {path}")
        result["cloud-core/" + path] = {
            "summary": counters["summary"],
            "missing_lines": counters["missing_lines"],
            "missing_branches": counters["missing_branches"],
            "excluded_lines": counters["excluded_lines"],
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--migrations", type=Path)
    args = parser.parse_args()
    measured = read_report(args.backend, "app")
    if args.migrations:
        measured.update(read_report(args.migrations, "migrations"))
    paths = subprocess.check_output(["git", "ls-files", "-z", "--", "*.py"], cwd=ROOT)
    files = {}
    errors = []
    for path in paths.decode().split("\0"):
        if not path:
            continue
        role = classify(path)
        counters = measured.pop(path, None)
        files[path] = {"role": role, "coverage": counters}
        if role == "unclassified":
            errors.append(f"Unclassified Python file: {path}")
        required = role == "backend" or (args.migrations and path.startswith("cloud-core/migrations/"))
        if required and counters is None:
            errors.append(f"Missing coverage entry: {path}")
        if counters is None:
            # Validate parsing separately. Compilation never contributes runtime hits.
            compile((ROOT / path).read_bytes(), path, "exec")
    errors.extend(f"Untracked coverage entry: {path}" for path in measured)
    outside = Counter(row["role"] for row in files.values() if row["coverage"] is None)
    result = {"tracked": len(files), "outside_reports": dict(outside), "files": files, "errors": errors}
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"{len(files)} tracked, {sum(outside.values())} outside reports: {dict(outside)}")
    if errors:
        raise SystemExit("\n".join(errors))


if __name__ == "__main__":
    main()
