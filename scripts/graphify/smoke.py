"""Smoke-test Graphify explain, path, query and the interactive export."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def check(graph, browser_path):
    file_id = "cloud_core_app_main"
    target = "cloud_core_app_core_logging_configure_logging"
    data = json.loads(graph.read_text(encoding="utf-8"))
    ids = {node["id"]: node for node in data["nodes"]}
    commands = (
        ("explain", (file_id,), ids[file_id]["label"]),
        ("path", (file_id, target), ids[target]["label"]),
        ("query", ("configure_logging", "--budget", "1200"), "cloud-core/app/core/logging.py"),
    )
    for name, args, expected in commands:
        result = subprocess.run(
            (sys.executable, "-m", "graphify", name, *args, "--graph", graph),
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=35,
            env={**os.environ, "PYTHONUTF8": "1"},
        )
        if result.returncode or expected not in result.stdout:
            raise RuntimeError(f"Graphify {name} exit {result.returncode}: {result.stderr[:1000]} {result.stdout[:800]}")
        print(f"Graphify {name}: PASS (exit {result.returncode})")

    html = graph.with_suffix(".html")
    renderer = re.search(r'<script src="(https://unpkg.com/vis-network@[^"]+)"\s+integrity="([^"]+)"',
                         html.read_text(encoding="utf-8"))
    if renderer is None:
        raise RuntimeError("Expected the pinned Graphify vis-network script with integrity metadata")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(html.as_uri(), wait_until="load", timeout=60_000)
        page.locator("canvas").wait_for(timeout=30_000)
        label = page.evaluate("() => nodesDS.get().find(node => node.label.length > 4).label")
        page.locator("#search").fill(label)
        page.locator("#search-results .search-item").filter(has_text=label).first.click()
        page.wait_for_function("network.getSelectedNodes().length === 1")
        if errors:
            raise RuntimeError(f"Graphify visualization errors: {errors[:3]}")
        browser.close()
    print("Graphify Chromium canvas and search selection: PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--browser")
    args = parser.parse_args()
    check(args.graph.resolve(), args.browser)
