"""Check Graphify's PDF reader and the shared graph. Only --publish writes a release.

Run with the Python installation that provides Graphify, from any directory.
On Windows the temporary snapshot uses the user's local Temp.
"""

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys


REPO = Path(__file__).resolve().parents[1]
SHARED = Path(os.environ["AIOL_GRAPHIFY_SHARED"]) if os.environ.get("AIOL_GRAPHIFY_SHARED") else REPO.parent / "AIOL-Workspace" / "AIOL-Graphify-Current"
GATEWAY = SHARED / "model-gateway" / "tools" / "AIOL_Shared_Graph_Gateway_v1.py"


def check_pdfs():
    import pypdf
    from graphify.detect import extract_pdf_text

    print(f"Graphify PDF reader: pypdf {pypdf.__version__} via {sys.executable}")
    fixtures = REPO / "cloud-core" / "tests" / "fixtures"
    cases = {
        "simple.pdf": ("Taranjabin", "Khorasan"),
        "tables.pdf": ("Composition Report", "Mannitol", "42.1"),
        "ruled.pdf": ("Amount", "Glucose", "18.7"),
        "with_image.pdf": ("See figure below.",),
        "empty.pdf": (),
        "broken.pdf": (),
    }
    for name, expected in cases.items():
        path = (fixtures / name).resolve(strict=True)
        # The deliberately truncated fixture can emit an EOF warning on stderr.
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            text = extract_pdf_text(path)
        warning = errors.getvalue().strip()
        if warning and (name != "broken.pdf" or warning != "EOF marker not found"):
            raise RuntimeError(f"{name}: {warning}")
        if any(term not in text for term in expected) or (not expected and text != ""):
            raise RuntimeError(f"Unexpected extraction for {name} ({len(text)} characters)")
        note = " (expected EOF warning)" if warning else ""
        print(f"PASS {name}: {len(text)} characters{note}")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO).decode("utf-8")


def update_args():
    paths = git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    folders = ("cloud-core/app/", "cloud-core/migrations/", "cloud-core/tests/", "cloud-core/scripts/")
    tools = {
        "graphify-repository-wide/ast_build.py",
        "graphify-repository-wide/finalize_labels.py",
        Path(__file__).resolve().relative_to(REPO).as_posix(),
    }
    args = ["update", "--agent", "codex", "--repo", str(REPO), "--include-tracked"]
    for path in sorted(paths):
        if path in tools or (path.startswith(folders) and path.endswith(".py")):
            args.extend(("--untracked", path))
    return args


def gateway(root, *args):
    cmd = [sys.executable, "-B", str(GATEWAY), "--root", str(root), *args]
    # Stream the native progress, then decode the gateway's final JSON object.
    lines = []
    skipped_pdf = False
    with subprocess.Popen(
        cmd, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace",
    ) as proc:
        for line in proc.stdout:
            if line.startswith("{"):
                lines.clear()
            if "PDF text extraction skipped" in line:
                skipped_pdf = True
            lines.append(line)
            if args[0] == "update":
                print(line, end="", flush=True)
    if proc.returncode or skipped_pdf:
        detail = "".join(lines)[-500:]
        raise RuntimeError(f"{args[0]} exit={proc.returncode}, PDF skipped={skipped_pdf}: {detail}")
    return json.loads("".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=SHARED, help="Gateway data directory")
    parser.add_argument("--publish", action="store_true", help="Update the Codex code layer after PDF tests")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    if os.name == "nt":
        temp = (Path.home() / "AppData" / "Local" / "Temp").resolve(strict=True)
        os.environ.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
    os.environ["PYTHONUTF8"] = "1"
    check_pdfs()
    before = gateway(root, "status")
    release = before["release"]
    if args.publish:
        result = gateway(root, *update_args())
        if result["status"] != "PUBLISHED" or result["release"] == release:
            raise RuntimeError("No new release was published")
        release = result["release"]
    verified = gateway(root, "verify")
    active = gateway(root, "status")
    if verified["status"] != "PASS" or active["status"] != "ACTIVE" or active["release"] != release:
        raise RuntimeError("The verified release is not the expected active release")
    if not active["central_unchanged"]:
        raise RuntimeError("The central graph changed")
    if args.publish and active["layers"]["codex"]["commit"] != git("rev-parse", "HEAD").strip():
        raise RuntimeError("The active Codex layer does not match the current commit")
    action = "Published and verified" if args.publish else "Verified existing release"
    print(f"{action} {release}: {verified['nodes']} nodes, {verified['links']} links")


if __name__ == "__main__":
    try:
        main()
    except (ImportError, OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"FAIL: {exc}")
