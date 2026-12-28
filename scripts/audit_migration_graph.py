"""Check Alembic revision identity and dependency closure without a database."""

import ast
from collections import Counter
from pathlib import Path

versions = Path(__file__).resolve().parents[1] / "cloud-core" / "migrations" / "versions"
revisions = {}
dependencies = {}
for path in sorted(versions.glob("*.py")):
    values = {}
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name) and target.id in {"revision", "down_revision"}:
                values[target.id] = ast.literal_eval(node.value)
    revision = values.get("revision")
    if not revision:
        raise SystemExit(f"Missing revision in {path}")
    revisions.setdefault(revision, []).append(path.name)
    parent = values.get("down_revision")
    dependencies[revision] = (parent,) if isinstance(parent, str) else tuple(parent or ())
duplicates = {key: paths for key, paths in revisions.items() if len(paths) > 1}
missing = {key: [item for item in parents if item not in revisions]
           for key, parents in dependencies.items() if any(item not in revisions for item in parents)}
heads = sorted(set(revisions) - {parent for parents in dependencies.values() for parent in parents})
print(f"files={sum(map(len, revisions.values()))} revisions={len(revisions)} heads={heads}")
print(f"duplicate_ids={duplicates} missing_dependencies={missing}")
if duplicates or missing or len(heads) != 1:
    raise SystemExit(1)
