#!/usr/bin/env python3
"""Archive the skills config/skill-slim.json retires, each in the directories its group names.

Usage: slim-skills.py [--apply] [--manifest PATH] [--home PATH] [--repo PATH] [--date YYYYMMDD]

Without --apply it only prints what it would move (dry-run). With --apply each listed skill found in one of
its group's target directories is moved, never deleted, to <archive>/<date>/<target>/<name>; move it back to
restore it. Only names the manifest lists are touched, and only in the targets of their own group.

Refused before anything moves (exit 2): a name that is not one plain directory name, a name listed twice
(case-insensitively), a repo-owned skill (a directory under <repo>/skills, case-insensitively), a group
without targets. A target directory that is itself a symlink is skipped, so a shared directory elsewhere is
never emptied through it; the same holds when a directory above it, below the home directory, is a symlink. A move that fails is reported and the rest continue; the run then exits 1 with the
counts of moved and failed skills.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")


class Refused(Exception):
    pass


def load(manifest: Path, repo: Path) -> tuple[str, list[tuple[str, str, list[str]]]]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    groups: list[tuple[str, str, list[str]]] = []
    seen: dict[str, str] = {}
    owned = {p.name.lower() for p in (repo / "skills").iterdir() if p.is_dir()} if (repo / "skills").is_dir() else set()
    def strings(value, what):
        # A string where a list belongs would be walked one character at a time ("~", "/", "." ...).
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise Refused(f"{what} must be a list of strings, got {type(value).__name__}")
        return value

    if not isinstance(data.get("archive"), str) or not isinstance(data.get("retire"), dict):
        raise Refused("the manifest needs a string `archive` and an object `retire`")
    for group, body in data["retire"].items():
        if not isinstance(body, dict):
            raise Refused(f"group {group} is not an object")
        targets = strings(body.get("targets"), f"group {group} targets")
        if not targets:
            raise Refused(f"group {group} has no targets")
        for target in targets:
            if not target.startswith("~/") or ".." in Path(target).parts:
                raise Refused(f"target {target!r} of group {group} is not a directory under ~/")
        for name in strings(body.get("names"), f"group {group} names"):
            if not NAME.fullmatch(name) or name in (".", ".."):
                raise Refused(f"{name!r} in group {group} is not one plain directory name")
            key = name.lower()
            if key in seen:
                raise Refused(f"{name} is listed twice (groups {seen[key]} and {group}, case-insensitively)")
            seen[key] = group
            if key in owned:
                raise Refused(
                    f"{name} (group {group}) is a repo-owned skill under {repo / 'skills'}; "
                    "a kept skill cannot be archived by a manifest edit"
                )
        for target in targets:
            groups.append((group, target, list(body["names"])))
    return data["archive"], groups


def expand(path: str, home: Path) -> Path:
    return home / path[2:] if path.startswith("~/") else Path(path)


def linked_part(base: Path, home: Path) -> Path | None:
    """The first path component from home down to base that is a symlink, if any."""
    try:
        parts = base.relative_to(home).parts
    except ValueError:
        return base if base.is_symlink() else None
    current = home
    for part in parts:
        current = current / part
        if current.is_symlink():
            return current
    return None


def label(target: str) -> str:
    return target.removeprefix("~/").replace("/", "_")


def free(dest: Path) -> Path:
    if not dest.exists() and not dest.is_symlink():
        return dest
    n = 2
    while True:
        candidate = dest.with_name(f"{dest.name}-{n}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        n += 1


def main(argv: list[str]) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--manifest", type=Path, default=here.parent / "config" / "skill-slim.json")
    ap.add_argument("--home", type=Path, default=Path.home())
    ap.add_argument("--repo", type=Path, default=here.parent)
    ap.add_argument("--date", default=dt.date.today().strftime("%Y%m%d"))
    args = ap.parse_args(argv)

    try:
        archive, groups = load(args.manifest, args.repo)
    except Refused as exc:
        print(f"refused: {args.manifest}: {exc}", file=sys.stderr)
        return 2

    root = expand(archive, args.home) / args.date
    moved = failed = 0
    touched: set[str] = set()
    for group, target, names in groups:
        base = expand(target, args.home)
        try:
            link = linked_part(base, args.home)
            if link is not None:
                print(f"skipped {base}: {link} is a symlink ({os.readlink(link)})")
                continue
            if not base.is_dir():
                continue
        except OSError as exc:
            print(f"failed {base}: {exc}", file=sys.stderr)
            failed += 1
            continue
        for name in names:
            source = base / name
            try:
                if not source.exists() and not source.is_symlink():
                    continue
                touched.add(target)
                dest = free(root / label(target) / name)
                if not args.apply:
                    print(f"would archive {source} -> {dest}")
                    moved += 1
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(os.fspath(source), os.fspath(dest))
            except OSError as exc:
                print(f"failed {source}: {exc}", file=sys.stderr)
                failed += 1
                continue
            print(f"archived {source} -> {dest}")
            moved += 1
    mode = "applied" if args.apply else "dry-run"
    verb = "archived" if args.apply else "to archive"
    print(f"{moved} skills {verb} from {len(touched)} directories, {failed} failed ({mode})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
