#!/usr/bin/env python3
"""Install the standalone Harmony RI skill. No package manager or device access."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL = "harmony-ri"
MARKER = ".harmony-ri-install.json"
METADATA = ("SKILL.md", "agents/openai.yaml")
LAUNCHERS = ("hri", "hri.cmd", "hri.py")
MODULES = ("__init__", "bridge", "commands", "communication", "evidence", "runtime")
DIRECTORIES = ("agents", "scripts", "scripts/harmony_ri")


class Conflict(Exception):
    pass


def kind(path):
    """Reject both POSIX links and Windows junctions, including broken links."""
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise Conflict("Refusing a linked path: " + path.name)
    if stat.S_ISDIR(entry.st_mode):
        return "directory"
    if stat.S_ISREG(entry.st_mode):
        return "file"
    raise Conflict("Refusing a special file: " + path.name)


def bundle():
    skill = ROOT / "skills" / SKILL
    for folder in (ROOT / "skills", skill, skill / "agents", ROOT / "harmony_ri"):
        if kind(folder) != "directory":
            raise Conflict("Missing source directory: " + folder.name)
    sources = {name: skill / name for name in METADATA}
    for name in (*LAUNCHERS, *(f"harmony_ri/{module}.py" for module in MODULES)):
        sources["scripts/" + name] = ROOT / name
    files = {}
    for name, path in sources.items():
        if kind(path) != "file":
            raise Conflict("Incomplete source bundle: " + name)
        files[name] = path.read_bytes()
    return files


def marker(files):
    manifest = {
        "owner": "harmony-ri/install-codex-v1",
        "sha256": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    return (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")


def installed(target):
    """Compare the actual tree. Never use a manifest entry as a filesystem path."""
    if kind(target) is None:
        return None
    if kind(target) != "directory" or kind(target / MARKER) != "file":
        raise Conflict("An unmanaged harmony-ri skill already exists.")
    files = {}
    for subdir in ("", *DIRECTORIES):
        folder = target / subdir
        if kind(folder) != "directory":
            raise Conflict("Incomplete installed skill: " + subdir)
        for item in folder.iterdir():
            name = item.relative_to(target).as_posix()
            entry = kind(item)
            if entry == "directory" and name in DIRECTORIES:
                continue
            if entry != "file" or not (
                name in METADATA or name == MARKER
                or name in ("scripts/" + launcher for launcher in LAUNCHERS)
                or re.fullmatch(r"scripts/harmony_ri/[A-Za-z_]\w*\.py", name)
            ):
                raise Conflict("Unexpected item in the installed skill: " + name)
            files[name] = item.read_bytes()
    recorded = files.pop(MARKER, None)
    if recorded != marker(files):
        raise Conflict("Installed skill has local changes. Preserve them before updating or removing.")
    return files


def replace(target, old, new):
    # Stage and swap on one filesystem. An interrupted transaction retains its
    # backup and blocks later installs until the owner has inspected it.
    transaction = target.parent / ".harmony-ri-install"
    try:
        transaction.mkdir(mode=0o700)
    except FileExistsError:
        raise Conflict("Another install or an interrupted update exists in .harmony-ri-install.")
    staged = transaction / "new"
    backup = transaction / "previous"
    try:
        if new is not None:
            staged.mkdir()
            for name, data in {**new, MARKER: marker(new)}.items():
                path = staged / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            if os.name != "nt":
                (staged / "scripts/hri").chmod(0o755)
        if installed(target) != old:
            raise Conflict("Installed skill changed during the operation.")
        if old is not None:
            target.rename(backup)
        try:
            if old is not None and installed(backup) != old:
                raise Conflict("Installed skill changed during the operation.")
            if new is not None:
                staged.rename(target)
        except BaseException:
            if old is not None and not os.path.lexists(target):
                backup.rename(target)
            raise
        if old is not None:
            shutil.rmtree(backup)
    finally:
        if staged.exists():
            shutil.rmtree(staged)
        if not os.path.lexists(backup):
            transaction.rmdir()


def manage(home, remove=False, dry_run=False):
    target = home / "skills" / SKILL
    for parent in (home, target.parent):
        if kind(parent) == "file":
            raise Conflict("Expected a directory: " + parent.name)
    old = installed(target)
    new = None if remove else bundle()
    if old == new:
        return "absent" if remove else "unchanged"
    action = "remove" if remove else ("install" if old is None else "update")
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        replace(target, old, new)
    return action


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--codex-home", default=os.environ.get("CODEX_HOME", str(Path.home() / ".codex")),
                        help="Codex root (default CODEX_HOME or ~/.codex)")
    parser.add_argument("--remove", action="store_true", help="Remove an unmodified managed copy")
    parser.add_argument("--dry-run", action="store_true", help="Check for conflicts without writing")
    args = parser.parse_args()
    if not args.codex_home.strip():
        parser.error("Codex home cannot be empty")
    path = args.codex_home
    if os.name == "nt" and re.match(r"^/[A-Za-z]/", path):
        path = path[1] + ":" + path[2:]  # Git Bash drive path in CODEX_HOME
    try:
        home = Path(path).expanduser().absolute()
        action = manage(home, args.remove, args.dry_run)
    except (OSError, Conflict, RuntimeError) as exc:
        print("harmony-ri: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(dict(action=action, dry_run=args.dry_run, target=str(home / "skills" / SKILL))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
