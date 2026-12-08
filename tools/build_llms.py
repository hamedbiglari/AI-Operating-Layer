#!/usr/bin/env python3
"""Build optional llms.txt files from public, indexable pages.

These files are optional discovery aids for some AI crawlers; they are not a
Google ranking requirement and are never treated as proof of indexing.
Usage: python3 -I tools/build_llms.py website --domain "https://<registered-domain>"
"""
from __future__ import annotations

import argparse
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.description = ""
        self.lang = ""
        self.robots = ""
        self.main_depth = 0
        self.main_seen = False
        self.in_title = False
        self.text_parts: list[str] = []
        self._skip_tags: list[str] = []

    def handle_starttag(self, tag: str, values: list[tuple[str, str | None]]) -> None:
        attrs = {key.lower(): (value or "") for key, value in values}
        if tag == "html":
            self.lang = attrs.get("lang", "en")
        if tag == "meta":
            if attrs.get("name", "").lower() == "description":
                self.description = attrs.get("content", "")
            if attrs.get("name", "").lower() == "robots":
                self.robots = attrs.get("content", "")
        if tag == "title":
            self.in_title = True
        if tag == "main":
            self.main_depth += 1
            self.main_seen = True
        if self.main_depth and not self._skip_tags and tag in {"script", "style", "svg", "template", "canvas", "form", "nav"}:
            self._skip_tags.append(tag)
        if self.main_depth and not self._skip_tags and tag in {"h1", "h2", "h3", "h4"}:
            self.text_parts.append("\n\n" + "#" * (int(tag[1]) + 1) + " ")
        if self.main_depth and not self._skip_tags and tag == "li":
            self.text_parts.append("\n- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag == "main" and self.main_depth:
            self.main_depth -= 1
        if self.main_depth and not self._skip_tags and tag in {"p", "li", "div", "section", "article", "header", "tr", "dd", "dt"}:
            self.text_parts.append("\n")
        if self._skip_tags and tag == self._skip_tags[-1]:
            self._skip_tags.pop()

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if self.main_depth and not self._skip_tags:
            self.text_parts.append(data)


def route_for(page: Path, root: Path) -> str:
    rel = page.relative_to(root).as_posix()
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel


def parse_page(path: Path) -> PageParser:
    parser = PageParser()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("--domain", required=True, help="real HTTPS production origin")
    args = ap.parse_args()
    root = args.root.resolve()
    if not (root / "index.html").is_file():
        ap.error(f"{root} does not contain index.html")
    domain = urlsplit(args.domain)
    try:
        port = domain.port
    except ValueError:
        ap.error("--domain contains an invalid port")
    if domain.scheme != "https" or not domain.hostname or domain.username or domain.password or port or domain.path not in ("", "/") or domain.query or domain.fragment:
        ap.error("--domain must be the real HTTPS origin configured for this site")
    host = domain.hostname.encode("idna").decode("ascii").lower()
    labels = host.split(".")
    if (
        len(labels) < 2
        or any(host == reserved or host.endswith("." + reserved) for reserved in {"example.com", "example.org", "example.net"})
        or any(host.endswith(suffix) for suffix in (".example", ".invalid", ".test", ".localhost", ".local", ".tld"))
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        ap.error("--domain contains an invalid hostname")
    origin = f"https://{host}"

    pages: list[tuple[Path, PageParser, str, str, str]] = []
    for path in sorted(root.rglob("*.html")):
        rel = path.relative_to(root).as_posix()
        if path.name in {"404.html", "offline.html"} or "/dashboard/" in f"/{rel}":
            continue
        doc = parse_page(path)
        if re.search(r"(?:^|[,;\s])(?:noindex|none)(?:$|[,;\s])", doc.robots.lower()):
            continue
        title = " ".join(" ".join(doc.title_parts).split())
        description = doc.description.strip()
        content = "".join(doc.text_parts)
        content = "\n".join(re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in content.splitlines())
        content = re.sub(r"\n{3,}", "\n\n", content).strip()
        if not title or not description:
            continue
        url = origin + route_for(path, root)
        pages.append((path, doc, title, description, content))

    if not pages:
        ap.error("no public pages with a title and description were found")
    home = next((row for row in pages if row[0].relative_to(root).as_posix() == "index.html"), pages[0])
    summary = home[3]
    head = [
        "# AI Operating Layer",
        "",
        f"> {summary}",
        "",
        "Optional page index generated from the public website. It does not replace crawlable HTML, canonical URLs, a sitemap, or Search Console verification.",
        "",
    ]
    groups: dict[str, list[str]] = {}
    for path, _doc, title, description, _content in pages:
        rel = path.relative_to(root).as_posix()
        if rel.startswith("blog/") or rel == "blog.html":
            group = "Articles"
        elif rel.startswith("downloads/"):
            group = "Downloads"
        elif rel in {"about.html", "contact.html"}:
            group = "Company"
        elif rel in {"privacy.html", "terms.html"}:
            group = "Policies"
        else:
            group = "Product"
        groups.setdefault(group, []).append(f"- [{title}]({origin + route_for(path, root)}): {description}")
    listing = []
    for group in ("Product", "Downloads", "Articles", "Company", "Policies"):
        if groups.get(group):
            listing.append(f"## {group}\n\n" + "\n".join(groups[group]))
    (root / "llms.txt").write_text("\n".join(head + listing).rstrip() + "\n", encoding="utf-8")

    full = list(head)
    for path, _doc, title, description, content in pages:
        full.extend([
            "\n---\n",
            f"# {title}",
            "",
            f"URL: {origin + route_for(path, root)}",
            "",
            f"> {description}",
            "",
            content,
        ])
    (root / "llms-full.txt").write_text("\n".join(full).rstrip() + "\n", encoding="utf-8")
    print(f"Generated optional llms files from {len(pages)} public pages at {origin}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
