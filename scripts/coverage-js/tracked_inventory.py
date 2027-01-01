"""Seed the coverage gap ledger from tracked paths, including unclassified files."""

import argparse
import json
import subprocess
from pathlib import Path


LANGUAGES = {
    ".bash": "shell",
    ".cjs": "javascript",
    ".htm": "html",
    ".html": "html",
    ".js": "javascript",
    ".kt": "kotlin",
    ".mako": "template",
    ".mjs": "javascript",
    ".nsh": "nsis",
    ".nsi": "nsis",
    ".php": "php",
    ".ps1": "powershell",
    ".psm1": "powershell",
    ".py": "python",
    ".rs": "rust",
    ".sh": "shell",
    ".sql": "sql",
    ".ts": "typescript",
    ".wxs": "wix",
    ".yaml": "yaml",
    ".yml": "yaml",
}


def inventory(root):
    tracked = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=root)
    for entry in tracked.decode("utf-8").split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        mode, _, stage = metadata.split()
        if stage != "0":
            raise ValueError(f"Resolve the unmerged path before inventorying: {name}")
        path = Path(name)
        language = LANGUAGES.get(path.suffix.lower())
        if path.name == "Dockerfile" or path.name.startswith("Dockerfile."):
            language = "dockerfile"
        if language is None and mode in {"100644", "100755"}:
            with (root / path).open("rb") as source:
                if source.read(2) == b"#!":
                    language = "shebang"
        yield {
            "path": name,
            "git_mode": mode,
            "candidate_language": language,
            "review": "pending",
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    entries = list(inventory(root))
    args.output.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    print(f"Recorded {len(entries)} tracked paths for scope and evidence review")


if __name__ == "__main__":
    main()
