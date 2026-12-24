"""Stage approved APK and Windows installer for inclusion in the static website."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zipfile


def stage(source, root, platform):
    suffix = {"windows": ".exe", "android": ".apk"}[platform]
    if source.suffix.lower() != suffix:
        raise ValueError(f"{platform}: expected {suffix}")
    root.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
        temp = Path(out.name)
    try:
        digest = hashlib.sha256()
        with source.open("rb") as src, temp.open("wb") as dst:
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(chunk)
                dst.write(chunk)
        if platform == "android":
            with zipfile.ZipFile(temp) as apk:
                if "AndroidManifest.xml" not in apk.namelist():
                    raise ValueError("Missing APK manifest")
        else:
            with temp.open("rb") as exe:
                if exe.read(2) != b"MZ":
                    raise ValueError("Missing executable header")
                exe.seek(60)
                exe.seek(int.from_bytes(exe.read(4), "little"))
                if exe.read(4) != b"PE\0\0":
                    raise ValueError("Missing PE signature")
        name = f"aiol-{platform}-{digest.hexdigest()}{suffix}"
        temp.chmod(0o644)
        os.replace(temp, root / name)
        return "installers/" + name
    finally:
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--android", type=Path, required=True, help="Approved signed APK")
    parser.add_argument("--windows", type=Path, required=True, help="Approved Windows installer")
    parser.add_argument("--downloads", type=Path, default=Path(__file__).resolve().parents[1] / "website/downloads")
    args = parser.parse_args()
    manifest = args.downloads / "releases.json"
    releases = json.loads(manifest.read_text(encoding="utf-8"))
    for platform in ("windows", "android"):
        releases[platform] = stage(getattr(args, platform), manifest.parent / "installers", platform)
    with tempfile.NamedTemporaryFile(dir=manifest.parent, mode="w", encoding="utf-8", delete=False) as out:
        temporary = Path(out.name)
        json.dump(releases, out, ensure_ascii=False, indent=2)
        out.write("\n")
    try:
        temporary.chmod(0o644)
        os.replace(temporary, manifest)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
