#!/usr/bin/env python3
"""Prepare a static website for production after its real HTTPS domain is known.

Usage:
    REAL_HTTPS_ORIGIN=https://your-registered-domain.example python3 -I tools/configure_site.py website --domain "$REAL_HTTPS_ORIGIN"

The domain is deliberately required. This script never guesses a production URL,
business address, price, review, or app-store release.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit


PLACEHOLDER = "https://aioperatinglayer.example"
RESERVED_SUFFIXES = (".example", ".invalid", ".test", ".localhost", ".local", ".tld")
RESERVED_DOMAINS = {"example.com", "example.org", "example.net"}
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
ET.register_namespace("", NS)


class HeadParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang = ""
        self.robots = ""
        self.canonicals: list[str] = []
        self.alternates: list[tuple[str, str]] = []
        self.meta: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, values: list[tuple[str, str | None]]) -> None:
        attrs = {key.lower(): (value or "") for key, value in values}
        if tag.lower() == "html":
            self.lang = attrs.get("lang", "").strip()
        if tag.lower() == "meta":
            self.meta.append(attrs)
            if attrs.get("name", "").lower() == "robots":
                self.robots = attrs.get("content", "")
        if tag.lower() == "link":
            rel = set(attrs.get("rel", "").lower().split())
            if "canonical" in rel and attrs.get("href"):
                self.canonicals.append(attrs["href"])
            if "alternate" in rel and attrs.get("hreflang") and attrs.get("href"):
                self.alternates.append((attrs["hreflang"], attrs["href"]))

    def handle_endtag(self, tag: str) -> None:
        pass

def parse_origin(value: str) -> str:
    parsed = urlsplit(value.strip())
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("--domain contains an invalid port") from exc
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or port
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("--domain must be an HTTPS origin without a path, port, query, or fragment")
    host = parsed.hostname.encode("idna").decode("ascii").lower()
    labels = host.split(".")
    if (
        len(labels) < 2
        or any(host == reserved or host.endswith("." + reserved) for reserved in RESERVED_DOMAINS)
        or any(host.endswith(suffix) for suffix in RESERVED_SUFFIXES)
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
    ):
        raise ValueError("--domain is a placeholder; provide the real production domain")
    return f"https://{host}"


def page_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.html") if p.is_file())


def inspect(source: str) -> HeadParser:
    parser = HeadParser()
    parser.feed(source)
    return parser


def indexable(path: Path, source: str) -> bool:
    rel = path.as_posix()
    meta = inspect(source)
    robots = meta.robots.lower()
    return (
        path.name != "404.html"
        and path.name != "offline.html"
        and not re.search(r"(?:^|[,;\s])noindex(?:$|[,;\s])", robots)
        and not re.search(r"(?:^|[,;\s])none(?:$|[,;\s])", robots)
        and "/dashboard/" not in f"/{rel}"
    )


def route_for(root: Path, path: Path) -> str:
    rel = path.relative_to(root).as_posix()
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel


def replace_link_tag(source: str, rel_name: str, tag: str) -> str:
    pattern = re.compile(r"<link\b[^>]*>", re.IGNORECASE)

    def keep(match: re.Match[str]) -> str:
        raw = match.group(0)
        attrs = {
            key.lower(): value
            for key, quote, value in re.findall(r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(["'])(.*?)\2""", raw)
        }
        rels = set(attrs.get("rel", "").lower().split())
        if rel_name == "canonical" and "canonical" in rels:
            return ""
        return raw

    source = pattern.sub(keep, source)
    match = re.search(r"</head\s*>", source, re.IGNORECASE)
    if not match:
        raise ValueError("HTML document has no closing </head>")
    return source[: match.start()] + tag + "\n" + source[match.start() :]


def replace_alternate_tags(source: str, targets: list[tuple[str, str]]) -> str:
    pattern = re.compile(r"<link\b[^>]*>", re.IGNORECASE)

    def keep(match: re.Match[str]) -> str:
        raw = match.group(0)
        attrs = {
            key.lower(): value
            for key, _, value in re.findall(r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(["'])(.*?)\2""", raw)
        }
        rels = set(attrs.get("rel", "").lower().split())
        if "alternate" in rels and attrs.get("hreflang"):
            return ""
        return raw

    source = pattern.sub(keep, source)
    tags = "\n".join(
        f'<link rel="alternate" hreflang="{html.escape(language, quote=True)}" href="{html.escape(url, quote=True)}">'
        for language, url in targets
    )
    match = re.search(r"</head\s*>", source, re.IGNORECASE)
    if not match:
        raise ValueError("HTML document has no closing </head>")
    return source[: match.start()] + (tags + "\n" if tags else "") + source[match.start() :]


def set_meta_property(source: str, property_name: str, value: str) -> str:
    pattern = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)

    def keep(match: re.Match[str]) -> str:
        raw = match.group(0)
        attrs = {
            key.lower(): val
            for key, _, val in re.findall(r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(["'])(.*?)\2""", raw)
        }
        return "" if attrs.get("property", "").lower() == property_name.lower() else raw

    source = pattern.sub(keep, source)
    tag = f'<meta property="{html.escape(property_name, quote=True)}" content="{html.escape(value, quote=True)}">'
    match = re.search(r"</head\s*>", source, re.IGNORECASE)
    if not match:
        raise ValueError("HTML document has no closing </head>")
    return source[: match.start()] + tag + "\n" + source[match.start() :]


def hreflang_targets(root: Path, page: Path, origin: str, published: set[Path]) -> list[tuple[str, str]]:
    rel = page.relative_to(root).as_posix()
    if rel.startswith("fa/"):
        en_rel = rel[3:]
        fa_rel = rel
    else:
        en_rel = rel
        fa_rel = "fa/" + rel
    en_path = root / en_rel
    fa_path = root / fa_rel
    if en_path not in published or fa_path not in published:
        return []
    return [
        ("en", origin + route_for(root, en_path)),
        ("fa-IR", origin + route_for(root, fa_path)),
        ("x-default", origin + route_for(root, en_path)),
    ]


def update_homepage_schema(path: Path, origin: str) -> None:
    source = path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>)(.*?)(</script\s*>)',
        re.IGNORECASE | re.DOTALL,
    )
    logo = origin + "/downloads/assets/aiol-logo.svg"
    organization_id = origin + "/#org"

    def rewrite(match: re.Match[str]) -> str:
        data = json.loads(match.group(2))
        if not isinstance(data, dict) or not isinstance(data.get("@graph"), list):
            return match.group(0)
        graph = []
        for node in data["@graph"]:
            if not isinstance(node, dict):
                graph.append(node)
                continue
            if "SoftwareApplication" in node.get("@type", [] if isinstance(node.get("@type"), list) else [node.get("@type")]):
                continue
            if node.get("@type") == "Organization":
                node["logo"] = logo
            if node.get("@type") == "WebPage":
                node["about"] = {"@id": organization_id}
            graph.append(node)
        data["@graph"] = graph
        return match.group(1) + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + match.group(3)

    updated = pattern.sub(rewrite, source)
    path.write_text(updated, encoding="utf-8")


def write_sitemap(root: Path, origin: str, published: set[Path]) -> int:
    urlset = ET.Element(f"{{{NS}}}urlset")
    for path in sorted(published):
        url = origin + route_for(root, path)
        entry = ET.SubElement(urlset, f"{{{NS}}}url")
        ET.SubElement(entry, f"{{{NS}}}loc").text = url
    tree = ET.ElementTree(urlset)
    ET.indent(tree, space="  ")
    tree.write(root / "sitemap.xml", encoding="utf-8", xml_declaration=True)
    (root / "robots.txt").write_text(
        "User-agent: *\n"
        "Allow: /\n"
        f"Sitemap: {origin}/sitemap.xml\n",
        encoding="utf-8",
    )
    return len(published)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="website root directory")
    parser.add_argument("--domain", required=True, help="real production HTTPS origin")
    args = parser.parse_args()
    root = args.root.resolve()
    if not (root / "index.html").is_file():
        parser.error(f"{root} does not contain index.html")
    try:
        origin = parse_origin(args.domain)
    except ValueError as exc:
        parser.error(str(exc))

    home_source = (root / "index.html").read_text(encoding="utf-8")
    current = inspect(home_source)
    old_origins = {PLACEHOLDER}
    for candidate in current.canonicals:
        parts = urlsplit(candidate)
        if parts.scheme in {"http", "https"} and parts.netloc:
            old_origins.add(f"{parts.scheme}://{parts.netloc}")
    for meta in current.meta:
        if meta.get("property", "").lower() == "og:url":
            parts = urlsplit(meta.get("content", ""))
            if parts.scheme in {"http", "https"} and parts.netloc:
                old_origins.add(f"{parts.scheme}://{parts.netloc}")

    text_suffixes = {".html", ".js", ".mjs", ".css", ".json", ".txt", ".xml", ".svg", ".webmanifest"}
    text_paths = {path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in text_suffixes}
    changed = 0
    for path in sorted(text_paths):
        source = path.read_text(encoding="utf-8")
        updated = source
        for old in sorted(old_origins, key=len, reverse=True):
            updated = updated.replace(old, origin)
        updated = updated.replace("/assets/icons/og-image.jpg", "/downloads/assets/chat-desktop.png")
        updated = updated.replace("/assets/icons/icon-512.png", "/downloads/assets/aiol-logo.svg")
        updated = re.sub(r'<meta property="og:image:type"[^>]*>\s*', "", updated, flags=re.IGNORECASE)
        updated = re.sub(r'<meta property="og:image:(?:width|height)"[^>]*>\s*', "", updated, flags=re.IGNORECASE)
        if updated != source:
            path.write_text(updated, encoding="utf-8")
            changed += 1

    published: set[Path] = set()
    for path in page_files(root):
        source = path.read_text(encoding="utf-8")
        if indexable(path, source):
            published.add(path)

    for path in sorted(published):
        source = path.read_text(encoding="utf-8")
        canonical = origin + route_for(root, path)
        source = replace_link_tag(
            source, "canonical",
            f'<link rel="canonical" href="{html.escape(canonical, quote=True)}">',
        )
        source = set_meta_property(source, "og:url", canonical)
        source = replace_alternate_tags(source, hreflang_targets(root, path, origin, published))
        (path).write_text(source, encoding="utf-8")

    homepage = root / "index.html"
    update_homepage_schema(homepage, origin)
    count = write_sitemap(root, origin, published)
    print(f"Configured {count} indexable pages at {origin}; updated {changed} source files.")
    if not any(path.relative_to(root).as_posix().startswith("fa/") for path in published):
        print("No Persian page counterparts exist yet; no hreflang tags were fabricated.")
    print("Sitemap and robots.txt are ready. Verify the real host, redirects, Search Console, and field performance after deployment.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
