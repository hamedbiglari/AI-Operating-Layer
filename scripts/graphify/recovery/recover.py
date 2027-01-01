"""Package and recover an AIOL Graphify installation without importing client profiles."""

import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

VERSION = "1.0.2"
HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[2]
CLIENTS = {
    "codex": ("codex", ".codex"),
    "claude": ("claude", ".claude"),
    "deepseek": ("deepseek", None),
    "gapgpt": ("gapgpt", None),
}
ASSETS = (
    "scripts/graphify/build.py",
    "scripts/graphify/shared.py",
    "scripts/graphify/requirements.txt",
    "scripts/graphify/source-receipt.json",
    "scripts/graphify/recovery/recover.py",
    "scripts/graphify/recovery/requirements-mcp.txt",
    "scripts/graphify/recovery/client.ps1",
    "scripts/graphify/recovery/clients.json",
    "scripts/graphify/recovery/SKILL.md",
    "scripts/graphify/recovery/README.md",
    "scripts/graphify/recovery/README.fa.md",
    "scripts/graphify/recovery/CHANGELOG.md",
)


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temporary = Path(tmp.name)
    try:
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def package_verify(directory):
    manifest = load(directory / "SHA256.json")
    expected = set(ASSETS)
    if manifest["version"] == "1.0.0":
        expected.remove("scripts/graphify/recovery/requirements-mcp.txt")
    if set(manifest["files"]) != expected:
        raise ValueError("Unexpected recovery manifest scope")
    for name, expected in manifest["files"].items():
        if digest(directory / name) != expected:
            raise ValueError(f"SHA-256 mismatch: {name}")
    return manifest


def package(kit, version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Version must be numeric major.minor.patch")
    target = kit / "versions" / version
    target.mkdir(parents=True, exist_ok=True)
    expected = {"version": version, "files": {name: digest(SOURCE / name) for name in ASSETS}}
    if (target / "SHA256.json").exists():
        if package_verify(target) != expected:
            raise ValueError("Version already exists with different contents; increment version")
    else:
        for name in ASSETS:
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                if digest(dest) != expected["files"][name]:
                    raise ValueError(f"Conflicting file in incomplete package: {name}")
            else:
                shutil.copyfile(SOURCE / name, dest)
        save(target / "SHA256.json", expected)
    select_package(kit, version)
    print(target)


def select_package(kit, version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Invalid kit version")
    target = kit / "versions" / version
    if package_verify(target)["version"] != version:
        raise ValueError("Kit directory and manifest version disagree")
    pointer = kit / "current.json"
    data = {"version": version, "manifest_sha256": digest(target / "SHA256.json")}
    if pointer.exists():
        previous = load(pointer)
        if previous == data:
            return
        save(kit / "history" / (stamp() + ".json"), previous)
    save(pointer, data)


def registration(args):
    return args.root / "Recovery-Kit" / "registrations" / (args.profile_id + ".json")


def source_repo(args):
    if args.repo is None:
        raise ValueError("Pass --repo with the AIOL checkout for Git provenance")
    repo = args.repo.resolve()
    if not (repo / "AGENTS.md").is_file() or not (repo / "cloud-core").is_dir():
        raise ValueError("The selected path is not an AIOL checkout")
    return repo


def graph(args):
    return args.root / "Shared" / "Application-Graph"


def runtime(args):
    return args.root / "Runtime" / "Application" / "Scripts" / "python.exe"


def config(args):
    repo = source_repo(args)
    env = {**os.environ, "AIOL_GRAPHIFY_HOME": str(args.root),
           "AIOL_CONTEXT_ROOT": str(repo), "AIOL_GRAPHIFY_ROOT": str(graph(args)),
           "AIOL_GRAPHIFY_REPO": str(repo)}
    return env


def run(command, env=None):
    return subprocess.run(command, env=env, check=True)


def shared(args, action, *options, capture=False):
    python = runtime(args)
    if not python.is_file():
        raise ValueError("Dedicated Python runtime is missing; use install with --runtime")
    command = [python, HERE.parent / "shared.py", "--root", graph(args), action, *options]
    if capture:
        return subprocess.check_output(command, env=config(args), text=True).strip()
    return run(command, config(args)).returncode


def install_runtime(args):
    exe = runtime(args)
    env = {**os.environ, "PIP_CACHE_DIR": str(args.root / "Cache" / "pip")}
    if not exe.exists():
        run([sys.executable, "-m", "venv", exe.parents[1]], env)
    pinned = next(line.split("==")[1] for line in (HERE.parent / "requirements.txt").read_text().splitlines()
                  if line.startswith("graphifyy=="))
    installed = subprocess.check_output(
        [exe, "-c", "from importlib.metadata import distributions; print(next((d.version for d in distributions(name='graphifyy')), ''))"],
        text=True,
    ).strip()
    if installed and installed != pinned:
        raise ValueError(f"Runtime contains Graphify {installed}; retain it and select a fresh runtime location")
    run([exe, "-m", "pip", "install", "-r", HERE.parent / "requirements.txt", "-r", HERE / "requirements-mcp.txt"], env)
    run([exe, "-m", "pip", "check"])


def skill_link(args, client):
    subdir = CLIENTS[client][1]
    if subdir is None:
        return None
    return args.profile / subdir / "skills" / "aiol-shared-graphify"


def install(args):
    env = config(args)
    if args.runtime:
        install_runtime(args)
    entries = selected(args)
    reg = registration(args)
    previous = load(reg) if reg.exists() else {}
    if previous and previous["profile"] != str(args.profile):
        raise ValueError("Profile ID already belongs to a different profile")
    skills = args.root / "Skills" / "AIOL-Shared"
    skills.mkdir(parents=True, exist_ok=True)
    skill = skills / "SKILL.md"
    if skill.exists() and digest(skill) != digest(HERE / "SKILL.md"):
        raise ValueError(f"Existing custom skill at {skill}; review before replacing")
    if not skill.exists():
        shutil.copyfile(HERE / "SKILL.md", skill)
    for client in entries:
        link = skill_link(args, client)
        if link is None:
            continue
        if os.path.lexists(link):
            if not link.is_junction() or link.resolve() != skills.resolve():
                raise ValueError(f"Existing skill registration has a different target: {link}")
            continue
        link.parent.mkdir(parents=True, exist_ok=True)
        script = "New-Item -ItemType Junction -Path $env:AIOL_SKILL_LINK -Target $env:AIOL_SKILL_TARGET -ErrorAction Stop | Out-Null"
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        run(["powershell.exe", "-NoProfile", "-EncodedCommand", encoded],
            {**os.environ, "AIOL_SKILL_LINK": str(link), "AIOL_SKILL_TARGET": str(skills)})
    result = {"profile": str(args.profile), "clients": sorted(set(previous.get("clients", [])) | set(entries)),
              "environment": {name: env[name] for name in ("AIOL_GRAPHIFY_HOME", "AIOL_CONTEXT_ROOT",
                                                          "AIOL_GRAPHIFY_ROOT", "AIOL_GRAPHIFY_REPO")}}
    if result != previous:
        if previous:
            save(reg.parent / "history" / (args.profile_id + "-" + stamp() + ".json"), previous)
        save(reg, result)
    print(json.dumps({"registration": str(reg), "clients": result["clients"]}, indent=2))


def detection(args):
    return {name: bool(shutil.which(executable) or (subdir and (args.profile / subdir).is_dir()))
            for name, (executable, subdir) in CLIENTS.items()}


def selected(args):
    if args.clients != ["auto"]:
        if "auto" in args.clients:
            raise ValueError("Use auto by itself or name the intended clients")
        return args.clients
    return [name for name, detected in detection(args).items() if detected]


def verify(args):
    if args.package:
        print(package_verify(args.package)["version"])
        return 0
    record = load(registration(args))
    env = config(args)
    if record["profile"] != str(args.profile) or any(env[key] != val for key, val in record["environment"].items()):
        raise ValueError("Registration does not match the selected profile and checkout")
    for client in args.clients if args.clients != ["auto"] else record["clients"]:
        if client not in record["clients"]:
            raise ValueError(f"Missing client registration: {client}")
        link = skill_link(args, client)
        skill = args.root / "Skills" / "AIOL-Shared" / "SKILL.md"
        if link is not None and (not link.is_junction() or link.resolve() != skill.parent.resolve()
                                 or digest(link / "SKILL.md") != digest(HERE / "SKILL.md")):
            raise ValueError(f"Broken or changed registration for {client}")
    return shared(args, "verify", "--revision", args.revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pack", "detect", "install", "verify", "update", "backup",
                                          "repair", "rollback", "mcp", "select-kit"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--profile", type=Path, default=Path.home())
    parser.add_argument("--profile-id", default="default")
    parser.add_argument("--clients", choices=("auto", *CLIENTS), nargs="+", default=["auto"])
    parser.add_argument("--runtime", action="store_true")
    parser.add_argument("--revision")
    parser.add_argument("--receipt")
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--package", type=Path)
    args = parser.parse_args()
    try:
        args.root = args.root.resolve()
        args.profile = args.profile.resolve()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", args.profile_id):
            raise ValueError("Invalid profile ID")
        kit = args.root / "Recovery-Kit"
        if args.action == "pack":
            package(kit, args.version)
        elif args.action == "select-kit":
            select_package(kit, args.version)
        elif args.action == "detect":
            print(json.dumps(detection(args), indent=2))
        elif args.action in ("install", "repair"):
            install(args)
        elif args.action == "verify":
            args.revision = args.revision or load(HERE.parent / "source-receipt.json")["source_commit"]
            return verify(args)
        elif args.action in ("update", "backup", "rollback", "mcp"):
            if args.action == "backup" or (args.action in ("update", "rollback") and (graph(args) / "current.json").exists()):
                path = kit / "graph-pointer-backups" / (stamp() + ".json")
                save(path, load(graph(args) / "current.json"))
                print(path)
                if args.action == "backup" and registration(args).exists():
                    save(path.with_name(path.stem + "-registration.json"), load(registration(args)))
            if args.action == "update":
                if not args.revision:
                    raise ValueError("Pass an approved --revision")
                return shared(args, "update", "--revision", args.revision)
            if args.action == "rollback":
                if not (args.revision and args.receipt):
                    raise ValueError("Pass --revision and --receipt from the earlier verified pointer")
                return shared(args, "repair", "--revision", args.revision, "--receipt-sha256", args.receipt)
            if args.action == "mcp":
                path = shared(args, "path", capture=True)
                run([runtime(args).with_name("graphify-mcp.exe"), "--transport", "stdio", "--graph", path],
                    config(args))
        return 0
    except subprocess.CalledProcessError as error:
        print(f"AIOL Graphify: child command exited {error.returncode}", file=sys.stderr)
        return error.returncode
    except (OSError, ValueError, KeyError) as error:
        print(f"AIOL Graphify: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
