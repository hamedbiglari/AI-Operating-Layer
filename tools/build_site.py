#!/usr/bin/env python3
"""Prepare website metadata and derived files using the assets in the current website tree.

Preview:
    python3 -I tools/build_site.py website

Production preparation, after the real domain is known:
    python3 -I tools/build_site.py website --domain "https://<registered-domain>"
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def run(script: Path, *args: str) -> None:
    subprocess.run([sys.executable, "-I", str(script), *args], check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="website root directory")
    parser.add_argument("--domain", help="real production HTTPS origin; omit for a local preview build")
    args = parser.parse_args()
    root = args.root.resolve()
    tools = Path(__file__).resolve().parent
    if not (root / "index.html").is_file():
        parser.error(f"{root} does not contain index.html")

    if args.domain:
        run(tools / "configure_site.py", str(root), "--domain", args.domain)
    run(tools / "crumbs.py", str(root))
    if args.domain:
        run(tools / "build_llms.py", str(root), "--domain", args.domain)
        print("Production metadata prepared. Run tools/check_seo.py website --require-production-domain before release.")
    else:
        print("Local preview prepared. No production domain was inferred or production metadata regenerated.")
        print("When the real domain is available, rerun with --domain https://<real-domain>.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
