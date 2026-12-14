#!/usr/bin/env python3
"""Archive the skills config/skill-slim.json retires, in every agent's skill directory.

Usage: slim-skills.py [--apply] [--manifest PATH] [--home PATH] [--repo PATH] [--date YYYYMMDD]

Without --apply it only prints what it would move (dry-run). With --apply each listed skill found
in a target directory (~/.claude/skills, ~/.codex/skills, ...) is moved, never deleted, to
<archive>/<date>/<target>/<name>; move it back to restore it. Only names the manifest lists are
touched. A manifest that lists a repo-owned skill (a directory under <repo>/skills) is refused
(exit 2) before anything moves, so a kept skill cannot be archived by a manifest edit.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path


def load(manifest: Path) -> tuple[list[str], str, list[str]]:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    names: list[str] = []
    for group in data["retire"].values():
        names.extend(group["names"])
    return data["targets"], data["archive"], names


def expand(path: str, home: Path) -> Path:
    return home / path[2:] if path.startswith("~/") else Path(path)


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

    targets, archive, names = load(args.manifest)
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        print(f"refused: {args.manifest} lists these names more than once: {', '.join(duplicates)}", file=sys.stderr)
        return 2
    owned = sorted(n for n in names if (args.repo / "skills" / n).is_dir())
    if owned:
        print(
            f"refused: {args.manifest} retires repo-owned skills {', '.join(owned)} "
            f"(present under {args.repo / 'skills'}); retire those through setup.sh RETIRED_SKILLS instead",
            file=sys.stderr,
        )
        return 2

    root = expand(archive, args.home) / args.date
    moved = 0
    touched = 0
    for target in targets:
        base = expand(target, args.home)
        if not base.is_dir():
            continue
        hits = [n for n in names if (base / n).exists() or (base / n).is_symlink()]
        if hits:
            touched += 1
        for name in hits:
            source = base / name
            dest = free(root / label(target) / name)
            if args.apply:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(os.fspath(source), os.fspath(dest))
                print(f"archived {source} -> {dest}")
            else:
                print(f"would archive {source} -> {dest}")
            moved += 1
    mode = "applied" if args.apply else "dry-run"
    print(f"{moved} skills {'archived' if args.apply else 'to archive'} from {touched} directories ({mode})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
