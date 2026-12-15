#!/usr/bin/env python3
"""Build a Grok-only copy of the Claude Code harness plugin whose hooks Grok can load without errors.

Usage: grok-harness-compat.py [--apply] [--home PATH] [--plugin ID]

Grok Build loads the hooks of Claude Code's installed plugins. The harness plugin's hooks/hooks.json uses Claude-only
events (Setup, PermissionRequest, TaskCreated, WorktreeCreate, ...), `type: "agent"` handlers and `async`, which Grok
reports as load errors at every session start ("Hooks loaded with 18 errors", 2026-12-15). Editing the plugin would
break Claude Code, so this writes ~/.grok/plugins/harness-grok/: every entry of the installed plugin linked back to it,
except hooks/hooks.json, which keeps only what Grok runs (its events, `command`/`http` handlers, no `if`), with the
fields Grok ignores (`async`, `asyncRewake`, `shell`, `statusMessage`, `headers`) removed. Grok ran those handlers in
the foreground without the fields already, so the hooks that ran keep running the same way.

~/.grok/config.toml must then disable `harness` and enable `harness-grok` under [plugins]; the script checks that and
says what is missing. Without --apply it only reports. A destination it did not write (no marker file) is refused.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

GROK_EVENTS = {
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionDenied", "Stop",
    "StopFailure", "StopCancelled", "Notification", "SubagentStart", "SubagentStop", "SubagentEnd", "PreCompact",
    "PostCompact", "SessionEnd",
}
RUNNABLE = {"command", "http"}
IGNORED_FIELDS = ("async", "asyncRewake", "shell", "statusMessage", "headers")
MARKER = ".grok-harness-compat.json"
# Grok reads a plugin's name from .grok-plugin/plugin.json first, then .claude-plugin/plugin.json; the harness ships
# both, so both are renamed (a copy still named `harness` is disabled with the original).
MANIFEST_DIRS = (".grok-plugin", ".claude-plugin")
NAME = "harness-grok"


def filter_hooks(data: dict) -> tuple[dict, dict]:
    """Return Grok-loadable hooks and what was dropped or stripped, by reason."""
    report: dict[str, list[str]] = {"event": [], "type": [], "if": [], "stripped": []}
    out: dict[str, list] = {}
    for event, groups in (data.get("hooks") or {}).items():
        if event not in GROK_EVENTS:
            report["event"].append(event)
            continue
        kept_groups = []
        for gi, group in enumerate(groups):
            kept = []
            for hi, handler in enumerate(group.get("hooks") or []):
                where = f"{event}[{gi}].hooks[{hi}]"
                if handler.get("type") not in RUNNABLE:
                    report["type"].append(f"{where} type={handler.get('type')}")
                    continue
                if handler.get("if") not in (None, False, "", [], {}):
                    report["if"].append(where)
                    continue
                clean = {k: v for k, v in handler.items() if k not in IGNORED_FIELDS}
                stripped = [k for k in IGNORED_FIELDS if handler.get(k) not in (None, False, "", [], {})]
                if stripped:
                    report["stripped"].append(f"{where} {','.join(stripped)}")
                kept.append(clean)
            if kept:
                kept_groups.append({**group, "hooks": kept})
        if kept_groups:
            out[event] = kept_groups
    return {**{k: v for k, v in data.items() if k != "hooks"}, "hooks": out}, report


def source_root(home: Path, plugin_id: str) -> Path:
    record = json.loads((home / ".claude/plugins/installed_plugins.json").read_text(encoding="utf-8"))
    entries = record.get("plugins", {}).get(plugin_id) or []
    if not entries:
        raise SystemExit(f"{plugin_id} is not installed (no entry in ~/.claude/plugins/installed_plugins.json)")
    root = Path(entries[-1]["installPath"])
    if not (root / "hooks/hooks.json").is_file():
        raise SystemExit(f"{root} has no hooks/hooks.json")
    return root


def build(src: Path, dest: Path) -> dict:
    data = json.loads((src / "hooks/hooks.json").read_text(encoding="utf-8"))
    filtered, report = filter_hooks(data)
    tmp = dest.with_name(dest.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    for entry in src.iterdir():
        if entry.name == "hooks" or entry.name in MANIFEST_DIRS:
            continue
        (tmp / entry.name).symlink_to(entry)
    (tmp / "hooks").mkdir()
    for entry in (src / "hooks").iterdir():
        if entry.name != "hooks.json":
            (tmp / "hooks" / entry.name).symlink_to(entry)
    (tmp / "hooks/hooks.json").write_text(json.dumps(filtered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest: dict = {}
    for folder in MANIFEST_DIRS:
        if not (src / folder).is_dir():
            continue
        (tmp / folder).mkdir()
        for entry in (src / folder).iterdir():
            if entry.name != "plugin.json":
                (tmp / folder / entry.name).symlink_to(entry)
                continue
            own = json.loads(entry.read_text(encoding="utf-8"))
            manifest = manifest or own
            own = {**own, "name": NAME,
                   "description": f"Grok-only copy of {own.get('name')} {own.get('version')} with hooks Grok can load "
                                  f"(scripts/grok-harness-compat.py in claude-code-skills)."}
            (tmp / folder / "plugin.json").write_text(json.dumps(own, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    kept = sum(len(g["hooks"]) for groups in filtered["hooks"].values() for g in groups)
    total = sum(len(g.get("hooks") or []) for groups in (data.get("hooks") or {}).values() for g in groups)
    summary = {"source": str(src), "version": manifest.get("version"), "handlers": total, "kept": kept, "report": report}
    (tmp / MARKER).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if dest.exists() or dest.is_symlink():
        shutil.rmtree(dest)
    tmp.rename(dest)
    return summary


def config_gaps(config: Path) -> list[str]:
    if not config.is_file():
        return [f"{config} does not exist"]
    try:
        import tomllib
    except ModuleNotFoundError:  # Python < 3.11
        return []
    plugins = tomllib.loads(config.read_text(encoding="utf-8")).get("plugins", {})
    gaps = []
    if NAME not in (plugins.get("enabled") or []):
        gaps.append(f'[plugins] enabled does not list "{NAME}"')
    if "harness" not in (plugins.get("disabled") or []):
        gaps.append('[plugins] disabled does not list "harness" (the original would load its 18 errors too)')
    return gaps


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--home", type=Path, default=Path.home())
    ap.add_argument("--plugin", default="harness@claude-code-harness-marketplace")
    args = ap.parse_args(argv)

    src = source_root(args.home, args.plugin)
    dest = args.home / ".grok/plugins" / NAME
    if (dest.exists() or dest.is_symlink()) and not (dest / MARKER).is_file():
        print(f"refused: {dest} exists and was not written by this script (no {MARKER})", file=sys.stderr)
        return 2
    if not args.apply:
        _, report = filter_hooks(json.loads((src / "hooks/hooks.json").read_text(encoding="utf-8")))
        print(f"would write {dest} from {src}: drop {len(report['event'])} events, {len(report['type'])} handlers by type, "
              f"{len(report['if'])} with if; strip fields from {len(report['stripped'])} (dry-run)")
    else:
        summary = build(src, dest)
        r = summary["report"]
        print(f"wrote {dest} from {src}: {summary['kept']} of {summary['handlers']} handlers kept; dropped events "
              f"{r['event']}, handlers {r['type'] + r['if']}; stripped {r['stripped']}")
    for gap in config_gaps(args.home / ".grok/config.toml"):
        print(f"config: {gap}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
