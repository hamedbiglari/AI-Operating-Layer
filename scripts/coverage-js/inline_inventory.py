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

    def __init__(self):
        super().__init__()
        self.entries = []

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        line, offset = self.getpos()
        if tag == "script" and "src" not in fields:
            script_type = (fields.get("type") or "").strip().lower()
            if script_type in self.script_types:
                self.entries.append({"line": line, "column": offset + 1, "kind": "script"})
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
        parser = InlineJavaScript()
        parser.feed((root / path).read_text(encoding="utf-8-sig"))
        parser.close()
        files.append({"path": path, "unmeasured_entries": parser.entries})

    Path(output).write_text(json.dumps({"files": files}, indent=2) + "\n", encoding="utf-8")
    count = sum(len(file["unmeasured_entries"]) for file in files)
    print(f"Inline JavaScript entry points outside standalone source measurement: {count}")


if __name__ == "__main__":
    main(sys.argv[1])
