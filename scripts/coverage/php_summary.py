"""Union Xdebug results from one build, retaining unloaded and dead-code entries."""

import json
import sys
from collections import defaultdict
from pathlib import Path


def pairs(values):
    return values.items() if isinstance(values, dict) else enumerate(values)


def role(path):
    if path.startswith("wordpress-plugin/tests/"):
        return "tests"
    if path.startswith("wordpress-plugin/"):
        return "plugin"
    if path.startswith("frontend/"):
        return "frontend"
    if path.startswith("scripts/"):
        return "tooling"
    return "unclassified"


def accumulate(units, data):
    for line, status in pairs(data["lines"]):
        if status not in (1, -1, -2):
            raise ValueError(f"Unexpected Xdebug line status {status}")
        if status == -2:
            units["dead_lines"][str(line)] = False
        else:
            units["lines"][str(line)] |= status == 1
    for name, function in pairs(data["functions"]):
        blocks = dict(pairs(function["branches"]))
        if not blocks:
            raise ValueError(f"Missing flow graph for {name}")
        if name != "{main}":
            entry = min(blocks.values(), key=lambda block: block["op_start"])
            units["functions"][name] |= bool(entry["hit"])
        for block in blocks.values():
            key = f"{name}@{block['op_start']}"
            units["blocks"][key] |= bool(block["hit"])
            hits = {str(i): hit for i, hit in pairs(block["out_hit"])}
            for index, target in pairs(block["out"]):
                edge = f"{key}:{index}->{target}"
                units["edges"][edge] |= bool(hits[str(index)])


def summarize(directory):
    paths = (directory / "tracked-php-files.txt").read_text(encoding="utf8").splitlines()
    files = {path: {"role": role(path), "coverage": None} for path in paths}
    raw = sorted(p for p in directory.glob("*.json") if p.name != "summary.json")
    if not raw:
        raise ValueError("No Xdebug reports found")
    observed = defaultdict(lambda: defaultdict(lambda: defaultdict(bool)))
    for report in raw:
        for source, data in json.loads(report.read_text(encoding="utf8")).items():
            path = source.removeprefix("/repo/")
            if path not in files:
                raise ValueError(f"Untracked PHP source: {source}")
            if files[path]["role"] != "tests":
                accumulate(observed[path], data)
    if not observed:
        raise ValueError("No first-party PHP was measured")
    totals = {}
    for path, units in observed.items():
        row = files[path]
        row["dead_lines"] = sorted(map(int, units["dead_lines"]))
        row["coverage"] = {}
        group = totals.setdefault(row["role"], {})
        for metric in ("lines", "functions", "blocks", "edges"):
            values = units[metric]
            covered = sum(values.values())
            row["coverage"][metric] = {
                "total": len(values), "covered": covered,
                "missing": [key for key, hit in values.items() if not hit],
            }
            counts = group.setdefault(metric, {"covered": 0, "total": 0})
            counts["covered"] += covered
            counts["total"] += len(values)
    unloaded = [path for path, row in files.items() if row["role"] != "tests" and path not in observed]
    return {"loaded_only": totals, "unloaded": unloaded, "files": files}


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    result = summarize(directory)
    (directory / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print("Loaded files only", result["loaded_only"])
    print("Unmeasured PHP", result["unloaded"])
    if any(row["role"] == "unclassified" for row in result["files"].values()):
        raise SystemExit("Unclassified PHP source")
