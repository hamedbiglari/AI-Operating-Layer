#!/usr/bin/env python3
"""Generate visible breadcrumbs from each page's existing BreadcrumbList JSON-LD."""
from __future__ import annotations

import glob
import html
import json
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class LanguageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang = "en"

    def handle_starttag(self, tag: str, values: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "html":
            self.lang = dict(values).get("lang") or "en"


def language(source: str) -> str:
    parser = LanguageParser()
    parser.feed(source)
    return "fa" if parser.lang.lower().startswith("fa") else "en"


def jsonld_objects(source: str):
    for block in re.findall(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script\s*>',
        source, re.IGNORECASE | re.DOTALL,
    ):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        stack = [data]
        while stack:
            value = stack.pop()
            if isinstance(value, dict):
                yield value
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)


def local_href(value: object, page: str, root: Path) -> str:
    if isinstance(value, dict):
        value = value.get("@id") or value.get("url") or ""
    parsed = urlsplit(str(value))
    target = unquote(parsed.path).lstrip("/")
    if not target:
        target = "index.html"
    if target.endswith("/"):
        target += "index.html"
    target_file = root / target
    if not target_file.exists() and target_file.is_dir():
        target_file = target_file / "index.html"
    if not target_file.exists():
        return ""
    return os.path.relpath(target_file, root / Path(page).parent).replace(os.sep, "/")


def make_nav(items: list[tuple[str, str]], lang: str) -> str:
    label = "مسیر صفحه" if lang == "fa" else "Breadcrumb"
    rows = []
    for i, (name, href) in enumerate(items):
        safe_name = html.escape(name)
        inner = f'<span aria-current="page">{safe_name}</span>' if i == len(items) - 1 else f'<a href="{html.escape(href, quote=True)}">{safe_name}</a>'
        rows.append(f"<li>{inner}</li>")
    return f'<nav class="crumbs" aria-label="{label}"><ol>{"".join(rows)}</ol></nav>'


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 -I tools/crumbs.py <website-root>")
    root = Path(sys.argv[1]).resolve()
    done = 0
    for raw in sorted(glob.glob("**/*.html", root_dir=root, recursive=True)):
        page = Path(raw)
        if raw in {"index.html", "fa/index.html", "offline.html"}:
            continue
        path = root / page
        source = path.read_text(encoding="utf-8")
        lang = language(source)
        is_404 = page.name == "404.html"
        items: list[tuple[str, str]] = []
        if is_404:
            home_path = "fa/index.html" if lang == "fa" else "index.html"
            items = [("خانه" if lang == "fa" else "Home", os.path.relpath(root / home_path, root / page.parent).replace(os.sep, "/")),
                     ("صفحه پیدا نشد" if lang == "fa" else "Page not found", "")]
        else:
            crumbs = next((obj for obj in jsonld_objects(source) if obj.get("@type") == "BreadcrumbList"), None)
            if not crumbs:
                continue
            elements = crumbs.get("itemListElement", [])
            if not isinstance(elements, list):
                continue
            for element in elements:
                if not isinstance(element, dict) or not element.get("name"):
                    continue
                href = local_href(element.get("item", ""), raw, root)
                items.append((str(element["name"]), href))
            if not items:
                continue

        nav = make_nav(items, lang)
        source = re.sub(r'<nav class="crumbs"[^>]*>.*?</nav>\s*', "", source, flags=re.IGNORECASE | re.DOTALL)
        anchor = re.search(
            r'(<(?:section|header)\b[^>]*class=["\'][^"\']*page-hero[^"\']*["\'][^>]*>\s*<div\b[^>]*class=["\'][^"\']*shell[^"\']*["\'][^>]*>\s*)',
            source, re.IGNORECASE,
        )
        if not anchor:
            anchor = re.search(r'(<main\b[^>]*id=["\']main["\'][^>]*>\s*)', source, re.IGNORECASE)
        if not anchor:
            print(f"SKIP {raw}: no main landmark")
            continue
        source = source[: anchor.end()] + nav + source[anchor.end() :]
        path.write_text(source, encoding="utf-8")
        done += 1
    print(f"Updated visible breadcrumbs on {done} pages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
