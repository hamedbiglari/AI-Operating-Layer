"""Build the AIOL graph from a clean Git export."""

import argparse
import ast
import faulthandler
import hashlib
import json
import os
import posixpath
import re
import sys
from collections import Counter
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path

import graphify.build as graph_build
from graphify.analyze import god_nodes, suggest_questions, surprising_connections
from graphify.build import build_from_json
from graphify.cluster import cluster, score_all
from graphify.detect import detect, save_manifest
from graphify.export import to_html, to_json
from graphify.extract import extract
from graphify.report import generate

# Paths repeat across thousands of graph entities from the same Git export.
graph_build._norm_source_file = lru_cache(maxsize=16384)(graph_build._norm_source_file)


def build(root, output, commit):
    output.mkdir(parents=True, exist_ok=True)
    detection = detect(root, cache_root=output.parent, google_workspace=False)
    files = detection["files"]
    print(
        "Graphify corpus",
        detection["total_files"],
        detection["total_words"],
        {kind: len(items) for kind, items in files.items()},
        flush=True,
    )
    (output / "corpus.json").write_text(
        json.dumps(
            {
                kind: [Path(f).relative_to(root).as_posix() for f in items]
                for kind, items in files.items()
            },
            indent=2,
        )
    )
    code = [Path(p) for p in files["code"]]
    extracted = extract(code, root=root, cache_root=output.parent, max_workers=3)
    nodes = extracted["nodes"]
    edges = extracted["edges"]
    print("AST extraction", len(nodes), len(edges), flush=True)
    file_ids = {}
    doc_count = 0
    docs = sorted(
        {Path(p) for p in files.get("document", [])}
        | set((root / "docs").rglob("*.html"))
    )
    docs_set = set(docs)
    declared = {
        p
        for p in root.rglob("*")
        if p.is_file()
        and (
            p.suffix.lower() in {".toml", ".nsh", ".wxs", ".ini", ".yml", ".yaml"}
            or p.name
            in {"package.json", "requirements.txt", "Dockerfile", ".coveragerc"}
        )
    }
    inputs = set(code) | set(docs) | declared
    for p in sorted(inputs):
        rel = p.relative_to(root).as_posix()
        ident = "aiol_file_" + hashlib.sha256(rel.encode()).hexdigest()[:20]
        file_ids[rel] = ident
        nodes.append(
            {
                "id": ident,
                "label": rel,
                "source_file": rel,
                "source_location": "L1",
                "file_type": "document" if p in docs_set else "code",
            }
        )

    def link(a, b, relation, rel, line):
        if a != b:
            edges.append(
                {
                    "source": a,
                    "target": b,
                    "relation": relation,
                    "confidence": "EXTRACTED",
                    "confidence_score": 1.0,
                    "source_file": rel,
                    "source_location": f"L{line}",
                }
            )

    raw_node_count = len(nodes) - len(file_ids)
    for n in nodes[:raw_node_count]:
        path = n.get("source_file", "")
        if not path:
            continue
        p = Path(path)
        path = (
            p.relative_to(root).as_posix()
            if p.is_absolute() and p.is_relative_to(root)
            else p.as_posix()
        )
        if path in file_ids:
            link(file_ids[path], n["id"], "contains", path, 1)

    def local_link(base, token):
        token = token.split("#", 1)[0].split("?", 1)[0].strip("<>")
        if not token or re.match(r"^\w+:", token):
            return None
        parent = base.relative_to(root).parent.as_posix()
        for rel in (
            posixpath.normpath(parent + "/" + token),
            posixpath.normpath(token.lstrip("/")),
        ):
            if rel in file_ids:
                return rel
        return None

    endpoint_total = 0
    dependency_total = 0
    doc_edges = 0
    package_ids = {}
    for p in sorted(inputs):
        rel = p.relative_to(root).as_posix()
        file_id = file_ids[rel]
        if p in docs_set:
            content = p.read_text(encoding="utf-8-sig", errors="replace")
            doc_count += 1
            for line, text in enumerate(content.splitlines(), 1):
                if heading := re.match(r"^#{1,4}\s+(.+)$", text):
                    section = f"{file_id}_section_{line}"
                    nodes.append(
                        {
                            "id": section,
                            "label": heading[1][:160],
                            "source_file": rel,
                            "source_location": f"L{line}",
                            "file_type": "document",
                        }
                    )
                    link(file_id, section, "contains", rel, line)
                for token in re.findall(r"\]\(([^ )]+)\)|`([\w./-]+\.[\w]+)`", text):
                    if related := local_link(p, token[0] or token[1]):
                        doc_edges += 1
                        link(file_id, file_ids[related], "references", rel, line)
        if rel.startswith("cloud-core/app/api/") and p.suffix == ".py":
            for n in ast.walk(ast.parse(p.read_bytes())):
                if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for dec in n.decorator_list:
                    if not (
                        isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr
                        in {
                            "get",
                            "post",
                            "patch",
                            "put",
                            "delete",
                            "options",
                            "head",
                            "websocket",
                        }
                        and dec.args
                        and isinstance(dec.args[0], ast.Constant)
                        and isinstance(dec.args[0].value, str)
                    ):
                        continue
                    ident = f"{file_id}_route_{dec.lineno}"
                    nodes.append(
                        {
                            "id": ident,
                            "label": f"{dec.func.attr.upper()} {dec.args[0].value}",
                            "source_location": f"L{dec.lineno}",
                            "source_file": rel,
                            "file_type": "code",
                        }
                    )
                    link(file_id, ident, "declares_route", rel, dec.lineno)
                    endpoint_total += 1
        deps = []
        if p.name == "requirements.txt":
            for line, text in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if match := re.match(
                    r"^([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\[|[<>=!~ @]|$)", text
                ):
                    deps.append(("pypi", match[1], line))
        if p.name == "package.json":
            data = json.loads(p.read_bytes())
            text = p.read_text(encoding="utf-8").splitlines()
            for group in (
                "dependencies",
                "devDependencies",
                "peerDependencies",
                "optionalDependencies",
            ):
                for name in data.get(group, {}):
                    deps.append(
                        (
                            "npm",
                            name,
                            next(
                                n
                                for n, v in enumerate(text, 1)
                                if json.dumps(name) in v
                            ),
                        )
                    )
        if p.name == "Cargo.toml":
            import tomllib

            data = tomllib.loads(p.read_text(encoding="utf-8"))
            text = p.read_text(encoding="utf-8").splitlines()
            for group in ("dependencies", "dev-dependencies", "build-dependencies"):
                tables = [data] + list(data.get("target", {}).values())
                for name in {name for table in tables for name in table.get(group, {})}:
                    line = next(
                        (
                            n
                            for n, val in enumerate(text, 1)
                            if re.match(r"^" + re.escape(name) + r"\s*=", val)
                        ),
                        1,
                    )
                    deps.append(("cargo", name, line))
        for ecosystem, name, line in deps:
            key = (ecosystem, name)
            if key not in package_ids:
                ident = (
                    "aiol_package_"
                    + hashlib.sha256(repr(key).encode()).hexdigest()[:20]
                )
                package_ids[key] = ident
                nodes.append(
                    {
                        "id": ident,
                        "label": f"{ecosystem}: {name}",
                        "source_file": rel,
                        "source_location": f"L{line}",
                        "file_type": "code",
                    }
                )
            link(file_id, package_ids[key], "declares_dependency", rel, line)
            dependency_total += 1
    print(
        "Structural source, route, documentation and dependency mapping complete",
        flush=True,
    )
    ids = {node["id"] for node in nodes}
    missing = Counter(
        "external-reference"
        if str(edge.get("target", "")).startswith("ref_")
        else "unresolved-endpoint"
        for edge in edges
        if edge.get("source") not in ids or edge.get("target") not in ids
    )
    health = {
        "raw_nodes": len(nodes),
        "raw_edges": len(edges),
        "endpoint_checks_before_graphify_build": dict(missing),
    }
    graph = build_from_json(extracted, root=root, directed=True)
    print("Built graph", graph.number_of_nodes(), graph.number_of_edges(), flush=True)
    assert graph.number_of_nodes() > 100 and graph.number_of_edges() > 100
    communities = cluster(graph)
    print("Graph communities", len(communities), flush=True)
    labels = {}
    for number, ids in communities.items():
        labels[number] = next(
            (
                graph.nodes[i].get("label", i)
                for i in sorted(ids, key=lambda i: (-graph.degree(i), i))
                if graph.nodes[i].get("source_file")
            ),
            f"Community {number}",
        )
    assert to_json(
        graph,
        communities,
        str(output / "graph.json"),
        built_at_commit=commit,
        community_labels=labels,
    )
    print("Graph JSON exported", flush=True)
    assert to_html(
        graph,
        communities,
        str(output / "graph.html"),
        community_labels=labels,
        node_limit=5000,
    )
    print("Graph HTML exported", flush=True)
    report = generate(
        graph,
        communities,
        score_all(graph, communities),
        labels,
        god_nodes(graph),
        surprising_connections(graph, communities),
        detection,
        {"input": 0, "output": 0},
        str(root),
        suggested_questions=suggest_questions(graph, communities, labels),
        built_at_commit=commit,
    )
    (output / "GRAPH_REPORT.md").write_text(report, encoding="utf-8")
    result = {
        "commit": commit,
        "tool": "Graphify " + version("graphifyy"),
        "method": "AST plus deterministic file, Markdown heading/link, route, and package declarations",
        "detected": {kind: len(items) for kind, items in files.items()},
        "file_nodes": len(file_ids),
        "document_files": doc_count,
        "document_reference_edges": doc_edges,
        "declared_api_routes": endpoint_total,
        "declared_dependency_edges": dependency_total,
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "communities": len(communities),
        "skipped_sensitive": [
            Path(p).name for p in detection.get("skipped_sensitive", [])
        ],
        "diagnostics": health,
        "token_cost": {"input": 0, "output": 0},
    }
    (output / "SOURCE.json").write_text(
        json.dumps(result, indent=2, default=str), encoding="utf-8"
    )
    (output / ".graphify_python").write_text(sys.executable, encoding="utf-8")
    # Stamp only trees we actually extracted. Raw media remain available for future review.
    previous = Path.cwd()
    os.chdir(output.parent)
    try:
        save_manifest(
            {"code": files["code"], "document": [str(p) for p in docs]}, root=root
        )
    finally:
        os.chdir(previous)
    print({k: v for k, v in result.items() if k != "diagnostics"}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="Directory extracted from git archive"
    )
    parser.add_argument(
        "output", type=Path, help="New output directory outside the source export"
    )
    parser.add_argument("commit", help="Full Git commit recorded in the source receipt")
    args = parser.parse_args()
    root = args.source.resolve()
    output = args.output.resolve()
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        parser.error("commit must be a full Git object ID from git rev-parse")
    if not (root / "cloud-core" / "app").is_dir() or (root / ".git").exists():
        parser.error("source must be an AIOL git archive export")
    if output.is_relative_to(root) or output.exists():
        parser.error("output must be a new directory outside the source export")
    faulthandler.dump_traceback_later(80, repeat=True)
    try:
        build(root, output, args.commit)
    finally:
        faulthandler.cancel_dump_traceback_later()
