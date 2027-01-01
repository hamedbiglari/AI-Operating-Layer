"""Build, verify and resolve one AIOL application graph per shared root."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(os.environ.get("AIOL_GRAPHIFY_REPO", Path(__file__).resolve().parents[2])).resolve()
HERE = Path(__file__).resolve().parent
ARTIFACTS = ("graph.json", "graph.html", "SOURCE.json", "GRAPH_REPORT.md", "corpus.json")
SCOPE = ("apps", "cloud-core", "frontend", "website", "wordpress-plugin", "docker-compose.yml")
OBJECT_ID = re.compile(r"[a-f0-9]{40}")
DIGEST = re.compile(r"[a-f0-9]{64}")


def git(*args):
    return subprocess.check_output(("git", "-C", REPO, *args))


def revision(ref):
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def tree(commit):
    return git("rev-parse", commit + "^{tree}").decode().strip()


def tracked(commit):
    return set(git("ls-tree", "-rz", "--name-only", commit, "--", *SCOPE).decode().split("\0")) - {""}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def validate(directory, commit):
    source = read(directory / "SOURCE.json")
    graph = read(directory / "graph.json")
    nodes = graph["nodes"]
    edges = graph["links"]
    ids = {node["id"] for node in nodes}
    if len(ids) != len(nodes) or any(e["source"] not in ids or e["target"] not in ids for e in edges):
        raise ValueError("Graph has duplicate IDs or unresolved endpoints")
    if (source["commit"] != commit or graph["built_at_commit"] != commit
            or source["nodes"] != len(nodes) or source["edges"] != len(edges)
            or not nodes or not edges):
        raise ValueError("Graph revision or counts disagree with SOURCE.json")
    paths = {item["source_file"] for item in nodes + edges if item.get("source_file")}
    paths.update(path for group in read(directory / "corpus.json").values() for path in group)
    invalid = paths - tracked(commit)
    if invalid:
        raise ValueError(f"{len(invalid)} graph source paths are outside the declared Git tree")
    return {
        "schema": 1,
        "source_commit": commit,
        "source_tree": tree(commit),
        "source_scope": list(SCOPE),
        "source_paths": len(paths),
        "source_paths_sha256": hashlib.sha256("\n".join(sorted(paths)).encode()).hexdigest(),
        "duplicate_ids": 0,
        "unresolved_edge_endpoints": 0,
        "nodes": len(nodes),
        "edges": len(edges),
        "communities": source["communities"],
        "tool": source["tool"],
        "artifact_sha256": {name: sha(directory / name) for name in ARTIFACTS},
    }


def active(root):
    pointer = read(root / "current.json")
    commit, digest = pointer["source_commit"], pointer["receipt_sha256"]
    if not OBJECT_ID.fullmatch(commit) or not DIGEST.fullmatch(digest):
        raise ValueError("Invalid shared graph pointer")
    directory = root / "versions" / f"{commit}-{digest}"
    if sha(directory / "receipt.json") != digest or not (directory / "graph.json").is_file():
        raise ValueError("Published graph is missing or its receipt changed")
    return directory, commit


def select(root, directory):
    digest = sha(directory / "receipt.json")
    commit = read(directory / "receipt.json")["source_commit"]
    with tempfile.NamedTemporaryFile(dir=root, prefix=".current-", delete=False) as file:
        temporary = Path(file.name)
    try:
        write(temporary, {"source_commit": commit, "receipt_sha256": digest})
        temporary.replace(root / "current.json")
    finally:
        temporary.unlink(missing_ok=True)


def update(root, commit):
    versions = root / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=root) as temporary:
        work = Path(temporary)
        source = work / "source"
        source.mkdir()
        archive = work / "source.tar"
        subprocess.run(("git", "-C", REPO, "archive", "-o", archive, commit, "--", *SCOPE), check=True)
        import tarfile

        with tarfile.open(archive) as exported:
            exported.extractall(source, filter="data")
        output = work / "graphify-out"
        subprocess.run((sys.executable, "-B", HERE / "build.py", source, output, commit), check=True)
        staged = work / "publish"
        staged.mkdir()
        for name in ARTIFACTS:
            (output / name).rename(staged / name)
        write(staged / "receipt.json", validate(staged, commit))
        dest = versions / f"{commit}-{sha(staged / 'receipt.json')}"
        try:
            staged.rename(dest)
        except OSError:
            if not dest.is_dir() or validate(dest, commit) != read(staged / "receipt.json"):
                raise
        select(root, dest)
        return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=os.getenv("AIOL_GRAPHIFY_ROOT"))
    parser.add_argument("action", choices=("update", "verify", "status", "path", "repair"))
    parser.add_argument("--revision", help="Git commit/ref for update, or expected commit/ref for verify and status")
    parser.add_argument("--receipt-sha256", help="Existing version receipt to reselect with repair")
    args = parser.parse_args()
    try:
        if args.root is None:
            raise ValueError("Set AIOL_GRAPHIFY_ROOT or pass --root")
        root = args.root.resolve()
        if root.is_relative_to(REPO):
            raise ValueError("Use a shared graph directory outside the project checkout")
        if args.action == "update":
            if not args.revision:
                raise ValueError("Specify --revision explicitly (for example, origin/main)")
            print(update(root, revision(args.revision)))
            return 0
        if args.action == "repair":
            if not args.revision or not DIGEST.fullmatch(args.receipt_sha256 or ""):
                raise ValueError("Repair requires --revision and --receipt-sha256 from an existing version")
            commit = revision(args.revision)
            directory = root / "versions" / f"{commit}-{args.receipt_sha256}"
            if sha(directory / "receipt.json") != args.receipt_sha256 or validate(directory, commit) != read(directory / "receipt.json"):
                raise ValueError("Cannot reselect a damaged graph version")
            select(root, directory)
        directory, commit = active(root)
        if args.action == "path":
            print(directory / "graph.json")
            return 0
        expected = revision(args.revision or "HEAD")
        if args.action == "verify" and validate(directory, commit) != read(directory / "receipt.json"):
            raise ValueError("Graph files do not match their receipt")
        # Ignore files outside extraction scope, including the live context documents.
        dirty = bool(git("status", "--porcelain", "--", *SCOPE).strip())
        print(json.dumps({"graph": str(directory / "graph.json"), "source_commit": commit,
                          "expected_commit": expected, "matches_revision": commit == expected,
                          "application_worktree_has_changes": dirty}, indent=2))
        return 0 if commit == expected and not dirty else 2
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"AIOL Graphify: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
