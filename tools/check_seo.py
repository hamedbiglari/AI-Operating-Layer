#!/usr/bin/env python3
"""Static, dependency-free SEO readiness audit for the current website tree.

Usage:
    python3 -I tools/check_seo.py website
    python3 -I tools/check_seo.py website --require-production-domain
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


PLACEHOLDER = "https://aioperatinglayer.example"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class PageInfo(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._title = False
        self._title_parts: list[str] = []
        self._h1_depth = 0
        self._h1_parts: list[str] = []
        self.h1s: list[str] = []
        self.lang = ""
        self.robots = ""
        self.meta: list[dict[str, str]] = []
        self.links: list[dict[str, str]] = []
        self.images: list[dict[str, str]] = []
        self.local_refs: list[str] = []
        self.jsonld: list[str] = []
        self._in_jsonld = False
        self._jsonld_parts: list[str] = []

    def handle_starttag(self, tag: str, values: list[tuple[str, str | None]]) -> None:
        attrs = {key.lower(): (value or "") for key, value in values}
        if tag == "html":
            self.lang = attrs.get("lang", "")
        elif tag == "title":
            self._title = True
        elif tag == "h1":
            self._h1_depth += 1
            if self._h1_depth == 1:
                self._h1_parts = []
                self.h1s.append("")
        elif tag == "meta":
            self.meta.append(attrs)
            if attrs.get("name", "").lower() == "robots":
                self.robots = attrs.get("content", "")
        elif tag == "link":
            self.links.append(attrs)
        elif tag == "img":
            self.images.append(attrs)

        if tag in {"a", "link"} and attrs.get("href"):
            self.local_refs.append(attrs["href"])
        if tag in {"img", "script", "iframe", "source", "video", "audio"}:
            for key in ("src", "poster"):
                if attrs.get(key):
                    self.local_refs.append(attrs[key])
            if attrs.get("srcset"):
                self.local_refs.extend(
                    part.strip().split()[0]
                    for part in attrs["srcset"].split(",")
                    if part.strip()
                )
        if tag == "script" and attrs.get("type", "").lower() == "application/ld+json":
            self._in_jsonld = True
            self._jsonld_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._title = False
            self.title = " ".join(" ".join(self._title_parts).split())
        elif tag == "h1" and self._h1_depth:
            self._h1_depth -= 1
            if self._h1_depth == 0:
                self.h1s[-1] = " ".join(" ".join(self._h1_parts).split())
        elif tag == "script" and self._in_jsonld:
            self.jsonld.append("".join(self._jsonld_parts))
            self._jsonld_parts = []
            self._in_jsonld = False

    def handle_data(self, data: str) -> None:
        if self._title:
            self._title_parts.append(data)
        if self._h1_depth:
            self._h1_parts.append(data)
        if self._in_jsonld:
            self._jsonld_parts.append(data)


def parse_origin(value: str) -> str | None:
    parsed = urlsplit(value.strip())
    try:
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or port:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    host = parsed.hostname.encode("idna").decode("ascii").lower()
    labels = host.split(".")
    if (
        len(labels) < 2
        or any(host == reserved or host.endswith("." + reserved) for reserved in {"example.com", "example.org", "example.net"})
        or any(host.endswith(suffix) for suffix in (".example", ".invalid", ".test", ".localhost", ".local", ".tld"))
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        return None
    return f"https://{host}"


def document(path: Path) -> tuple[str, PageInfo]:
    source = path.read_text(encoding="utf-8")
    parser = PageInfo()
    parser.feed(source)
    return source, parser


def is_indexable(path: Path, info: PageInfo) -> bool:
    rel = path.as_posix()
    return (
        path.name not in {"404.html", "offline.html"}
        and "/dashboard/" not in f"/{rel}"
        and "/web-app/" not in f"/{rel}"
        and not re.search(r"(?:^|[,;\s])(?:noindex|none)(?:$|[,;\s])", info.robots.lower())
    )


def route_for(path: Path, root: Path) -> str:
    rel = path.relative_to(root).as_posix()
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel


def content_attr(info: PageInfo, name: str) -> str:
    return next(
        (meta.get("content", "").strip() for meta in info.meta if meta.get("name", "").lower() == name.lower()),
        "",
    )


def property_attr(info: PageInfo, name: str) -> str:
    return next(
        (meta.get("content", "").strip() for meta in info.meta if meta.get("property", "").lower() == name.lower()),
        "",
    )


def check_local_ref(root: Path, page: Path, ref: str, origin: str | None) -> str | None:
    ref = html.unescape(ref.strip())
    if not ref or ref.startswith("#"):
        return None
    parts = urlsplit(ref)
    if parts.scheme.lower() in {"mailto", "tel", "javascript", "data", "blob"} or ref.startswith("//"):
        return None
    if parts.netloc:
        if not origin or f"{parts.scheme.lower()}://{parts.netloc.lower()}" != origin:
            return None
    target_path = unquote(parts.path)
    if not target_path:
        return None
    if target_path.startswith("/"):
        target = root / target_path.lstrip("/")
    else:
        target = page.parent / target_path
    try:
        target = target.resolve()
        target.relative_to(root.resolve())
    except ValueError:
        return f"link escapes website root: {ref}"
    if target.is_dir():
        target = target / "index.html"
    if not target.exists():
        return f"broken local reference {ref}"
    return None


def expected_urls(origin: str, indexable: list[Path], root: Path) -> set[str]:
    return {origin + route_for(path, root) for path in indexable}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("--domain", help="expected production HTTPS origin")
    ap.add_argument("--require-production-domain", action="store_true")
    args = ap.parse_args()
    root = args.root.resolve()
    if not (root / "index.html").is_file():
        ap.error(f"{root} does not contain index.html")

    failures: list[str] = []
    notes: list[str] = []
    paths = sorted(root.rglob("*.html"))
    loaded = [(path, *document(path)) for path in paths]
    home = next((info for path, _source, info in loaded if path == root / "index.html"), None)
    candidates: list[str] = []
    if args.domain:
        configured = parse_origin(args.domain)
        if not configured:
            failures.append("--domain must be a real HTTPS origin without a port, path, query, or fragment")
        else:
            candidates.append(configured)
    if home:
        candidates.extend(link.get("href", "") for link in home.links if "canonical" in link.get("rel", "").lower().split())
        candidates.append(property_attr(home, "og:url"))
    if not args.domain and home:
        home_source = next(source for path, source, _info in loaded if path == root / "index.html")
        match = re.search(r"https?://[A-Za-z0-9.-]+", home_source)
        if match:
            candidates.append(match.group(0))
    origin = next((parsed for candidate in candidates if candidate and (parsed := parse_origin(candidate))), None)
    production_origin = bool(origin)
    if not production_origin:
        notes.append("A real production domain is not configured; canonical, sitemap, and live indexing cannot be verified.")
        if args.require_production_domain:
            failures.append("a real HTTPS production domain is required")

    indexable: list[Path] = []
    titles: Counter[str] = Counter()
    descriptions: Counter[str] = Counter()
    for path, source, info in loaded:
        if is_indexable(path, info):
            indexable.append(path)
            if not info.title:
                failures.append(f"{path.relative_to(root)}: missing title")
            else:
                titles[info.title] += 1
            description = content_attr(info, "description")
            if not description:
                failures.append(f"{path.relative_to(root)}: missing meta description")
            else:
                descriptions[description] += 1
            if len(info.h1s) != 1 or not info.h1s[0]:
                failures.append(f"{path.relative_to(root)}: expected exactly one non-empty H1, found {len(info.h1s)}")
            if production_origin:
                canonicals = [
                    link.get("href", "")
                    for link in info.links
                    if "canonical" in link.get("rel", "").lower().split()
                ]
                expected = origin + route_for(path, root)
                if canonicals != [expected]:
                    failures.append(f"{path.relative_to(root)}: canonical should be exactly {expected}")
                og_url = property_attr(info, "og:url")
                if og_url and og_url != expected:
                    failures.append(f"{path.relative_to(root)}: og:url differs from canonical")
            for image in info.images:
                if "alt" not in image:
                    failures.append(f"{path.relative_to(root)}: image is missing an alt attribute")
            if not any("icon" in link.get("rel", "").lower().split() for link in info.links):
                notes.append(f"{path.relative_to(root)}: no favicon link")
            og_image = property_attr(info, "og:image")
            if og_image:
                issue = check_local_ref(root, path, og_image, origin)
                if issue:
                    failures.append(f"{path.relative_to(root)}: {issue}")
            else:
                notes.append(f"{path.relative_to(root)}: no Open Graph image")

        for block in info.jsonld:
            try:
                json.loads(block)
            except ValueError as exc:
                failures.append(f"{path.relative_to(root)}: invalid JSON-LD ({exc})")
        for ref in info.local_refs:
            issue = check_local_ref(root, path, ref, origin)
            if issue:
                failures.append(f"{path.relative_to(root)}: {issue}")
        if "aioperatinglayer.example" in source:
            if production_origin:
                failures.append(f"{path.relative_to(root)}: placeholder domain remains in HTML")
            else:
                notes.append(f"{path.relative_to(root)}: placeholder domain remains until real-domain configuration")

    for label, counts in (("title", titles), ("meta description", descriptions)):
        for value, count in counts.items():
            if count > 1:
                failures.append(f"duplicate {label} ({count} pages): {value}")

    expected = expected_urls(origin, indexable, root) if origin else set()
    sitemap = root / "sitemap.xml"
    robots = root / "robots.txt"
    if production_origin:
        if not sitemap.is_file():
            failures.append("sitemap.xml is missing")
        else:
            try:
                tree = ET.parse(sitemap)
                locations = {
                    node.text.strip()
                    for node in tree.findall(f".//{SITEMAP_NS}loc")
                    if node.text and node.text.strip()
                }
                if locations != expected:
                    failures.append(
                        f"sitemap differs from indexable pages: missing {sorted(expected - locations)}, "
                        f"extra {sorted(locations - expected)}"
                    )
            except (ET.ParseError, OSError) as exc:
                failures.append(f"sitemap.xml is invalid: {exc}")
        if not robots.is_file():
            failures.append("robots.txt is missing")
        else:
            robots_text = robots.read_text(encoding="utf-8")
            if f"Sitemap: {origin}/sitemap.xml" not in robots_text:
                failures.append("robots.txt does not reference the production sitemap")
        for path, _source, info in loaded:
            if not is_indexable(path, info):
                continue
            for language, href in (
                (item.get("hreflang", ""), item.get("href", ""))
                for item in info.links
                if "alternate" in item.get("rel", "").lower().split() and item.get("hreflang")
            ):
                if href not in expected:
                    failures.append(f"{path.relative_to(root)}: hreflang {language} target is not an indexable page: {href}")
    else:
        if not sitemap.is_file():
            notes.append("sitemap.xml will be generated after the real domain is supplied")
        if not robots.is_file():
            notes.append("robots.txt will be generated after the real domain is supplied")

    print(f"Scanned {len(paths)} HTML pages; {len(indexable)} currently indexable.")
    for note in dict.fromkeys(notes):
        print("NOTE:", note)
    for failure in failures:
        print("FAIL:", failure)
    print("RESULT:", "PASS" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
