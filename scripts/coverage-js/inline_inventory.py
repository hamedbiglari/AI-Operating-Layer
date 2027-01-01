"""List inline JavaScript entry points alongside the standalone coverage map."""

import json
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path


class InlineJavaScript(HTMLParser):
    script_types = {
        "", "module", "text/javascript", "application/javascript",
        "text/ecmascript", "application/ecmascript",
    }

    def __init__(self, source):
        super().__init__()
        self.entries = []
        self.current = None
        self.lines = source.split("\n")
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + self.width(line) + 1)

    @staticmethod
    def width(text):
        # JavaScript string slicing and Istanbul columns use UTF-16 units.
        return len(text.encode("utf-16-le")) // 2

    def position(self):
        line, offset = self.getpos()
        return self.starts[line - 1] + self.width(self.lines[line - 1][:offset])

    def handle_endtag(self, tag):
        if tag == "script" and self.current is not None:
            self.current["end"] = self.position()
            self.current = None

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        line, offset = self.getpos()
        if tag == "script" and "src" not in fields:
            script_type = (fields.get("type") or "").strip().lower()
            if script_type in self.script_types:
                self.current = {
                    "line": line, "column": offset + 1, "kind": "script",
                    "start": self.position() + self.width(self.get_starttag_text()),
                    "module": script_type == "module",
                }
                self.entries.append(self.current)
        for name, value in attrs:
            if name.startswith("on") and value:
                self.entries.append({"line": line, "column": offset + 1, "kind": name})


def main(output):
    root = Path(__file__).resolve().parents[2]
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "*.html", "*.htm"], cwd=root)
    files = []
    for path in tracked.decode("utf-8").split("\0"):
        if not path.startswith(("website/", "frontend/", "apps/shared/app/", "wordpress-plugin/")):
            continue
        source = (root / path).read_bytes().decode("utf-8")
        parser = InlineJavaScript(source)
        parser.feed(source)
        parser.close()
        if parser.current:
            raise ValueError(f"Unclosed inline script in {path}")
        files.append({"path": path, "entries": parser.entries})

    payload = json.dumps({"files": files}, indent=2) + "\n"
    if output == "-":
        print(payload, end="")
    else:
        Path(output).write_text(payload, encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
