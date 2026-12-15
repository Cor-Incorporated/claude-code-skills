#!/bin/bash
# setup.sh — Install claude-code-skills + third-party dependencies
set -euo pipefail

CLAUDE_DIR="$HOME/.claude"
SKILLS_DIR="$HOME/.claude/skills"
RULES_DIR="$HOME/.claude/rules"
HOOKS_DIR="$HOME/.claude/hooks"
CODEX_HOOKS_DIR="$HOME/.codex/hooks"
CURSOR_HOOKS_DIR="$HOME/.cursor/hooks"
SCRIPTS_DIR="$HOME/.claude/scripts"
REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
OPENCODE_CONFIG="$HOME/.config/opencode/opencode.jsonc"

echo "=== Claude Code Skills Setup ==="
echo ""

# Branch guard (CC-D3 / ADR-006 rewind prevention):
# main historically carried ~63 hook registrations. Copying from non-develop
# rewinds the minimal safety net. Canonical deploy branch is develop only.
# See docs/CANONICAL-STATE.md.
current_branch="$(git -C "$REPO_DIR" branch --show-current 2>/dev/null || true)"
if [ "$current_branch" != "develop" ]; then
  echo "develop 以外から setup 禁止 (current: ${current_branch:-unknown})"
  echo "  Checkout develop and re-run. Ref: docs/CANONICAL-STATE.md"
  exit 1
fi

# Plugin id guard (2026-10-30 harness-pdca): settings.json is copied over the
# live file below, so an enabledPlugins id that no longer matches the installed
# plugin silently disables it. The harness plugin was renamed
# claude-code-harness@… → harness@…; copying the old id would have switched off
# RUNTIME_FLOOR and R01–R13 for every new session. Refuse and name both ids.
# tests/test-runtime-floor-allowlist.sh L4 checks the same pair.
installed_plugins="$CLAUDE_DIR/plugins/installed_plugins.json"
if [ -f "$installed_plugins" ] && command -v python3 >/dev/null 2>&1; then
  if ! python3 "$REPO_DIR/scripts/check-plugin-ids.py" "$REPO_DIR/settings.json" "$installed_plugins" "$CLAUDE_DIR/settings.json"; then
    echo "settings.json の enabledPlugins が実際のインストールと一致しないため setup を中止"
    echo "  settings.json を直すか plugin をインストールしてから再実行。Ref: docs/CANONICAL-STATE.md"
    exit 1
  fi
fi

# 1. Copy settings
# NOTE: settings.json is overwritten from master on every setup. Store env vars
# (API tokens, model config, base URL) in settings.local.json — Claude Code merges
# settings.json + settings.local.json (local takes precedence), and the sanitize
# step below preserves settings.local.json's env (only strips permissions).
echo "[1/9] Installing settings..."
mkdir -p "$CLAUDE_DIR"
cp "$REPO_DIR/settings.json" "$CLAUDE_DIR/settings.json"
echo "  Copied settings.json to $CLAUDE_DIR/settings.json"

# 2. Sanitize local settings overrides
echo "[2/9] Sanitizing local settings overrides..."
bash "$REPO_DIR/scripts/sanitize-local-permissions.sh" \
  "$CLAUDE_DIR/settings.local.json" \
  "$REPO_DIR/.claude/settings.local.json"

# 3. Copy skills
echo "[3/9] Installing skills..."
for d in "$REPO_DIR"/skills/*/; do
  skill_name=$(basename "$d")
  # never deploy retirement holding area
  if [ "$skill_name" = "_unused" ]; then
    continue
  fi
  if [ -d "$SKILLS_DIR/$skill_name" ]; then
    echo "  ↻ $skill_name (updating)"
  else
    echo "  + $skill_name (new)"
  fi
  cp -r "$d" "$SKILLS_DIR/$skill_name"
done

# 4. Copy rules
echo "[4/9] Installing rules..."
mkdir -p "$RULES_DIR"
cp "$REPO_DIR"/rules/*.md "$RULES_DIR/"
echo "  Copied $( (ls "$REPO_DIR"/rules/*.md 2>/dev/null || true) | wc -l | tr -d ' ') rule files"

# 5. Copy hooks
echo "[5/9] Installing hooks..."
mkdir -p "$HOOKS_DIR"
cp "$REPO_DIR"/hooks/*.sh "$HOOKS_DIR/"
# H6 ledger helper and any non-top-level hook support files
if [ -d "$REPO_DIR/hooks/lib" ]; then
  mkdir -p "$HOOKS_DIR/lib"
  cp -R "$REPO_DIR"/hooks/lib/. "$HOOKS_DIR/lib/"
  chmod +x "$HOOKS_DIR"/lib/*.sh 2>/dev/null || true
  echo "  Copied hooks/lib support scripts"
fi
chmod +x "$HOOKS_DIR"/*.sh
SH_COUNT=$( (ls "$REPO_DIR"/hooks/*.sh 2>/dev/null || true) | wc -l | tr -d ' ')
echo "  Copied ${SH_COUNT} shell hook scripts"
mkdir -p "$CODEX_HOOKS_DIR"
cp "$REPO_DIR/hooks/codex/protect-branches-codex.sh" "$CODEX_HOOKS_DIR/protect-branches-codex.sh"
chmod +x "$CODEX_HOOKS_DIR/protect-branches-codex.sh"
echo "  Copied Codex protect-branches hook"
# H1 非進捗ランタイム (block half). Both Codex PreToolUse hooks must run; this
# one is additional to protect-branches-codex.sh, never a replacement.
cp "$REPO_DIR/hooks/codex/h1-stall-runtime.sh" "$CODEX_HOOKS_DIR/h1-stall-runtime.sh"
chmod +x "$CODEX_HOOKS_DIR/h1-stall-runtime.sh"
echo "  Copied Codex H1 stall-runtime hook"
python3 "$REPO_DIR/scripts/register-codex-h1-hooks.py" \
  "$HOME/.codex/hooks.json" "$CODEX_HOOKS_DIR"
mkdir -p "$CURSOR_HOOKS_DIR"
cp "$REPO_DIR/hooks/cursor/git-guard.sh" "$CURSOR_HOOKS_DIR/git-guard.sh"
chmod +x "$CURSOR_HOOKS_DIR/git-guard.sh"
echo "  Copied Cursor git-guard hook"
# H17 common control (aidd-governance#174): one oracle, four real entries.
cp "$REPO_DIR/hooks/codex/aidd-cc-codex.sh" "$CODEX_HOOKS_DIR/aidd-cc-codex.sh"
chmod +x "$CODEX_HOOKS_DIR/aidd-cc-codex.sh"
cp "$REPO_DIR/hooks/cursor/aidd-cc-cursor.sh" "$CURSOR_HOOKS_DIR/aidd-cc-cursor.sh"
chmod +x "$CURSOR_HOOKS_DIR/aidd-cc-cursor.sh"
mkdir -p "$(dirname "$OPENCODE_CONFIG")/plugins"
cp "$REPO_DIR/opencode/aidd-cc.ts" "$(dirname "$OPENCODE_CONFIG")/plugins/aidd-cc.ts"
python3 "$REPO_DIR/scripts/register-aidd-cc-hooks.py" \
  --codex "$HOME/.codex/hooks.json" --cursor "$HOME/.cursor/hooks.json" --opencode "$OPENCODE_CONFIG"
echo "  Copied + registered H17 common control (codex / cursor / opencode)"
# OpenCode 2.x (upstream @opencode/cli): the plugin is a DIRECTORY (`<dir>/index.ts`, `export default { id, setup }`),
# deployed next to the 1.x file; the `opencode2` launcher lists it in its own XDG config (~/.opencode-2) so the 1.x
# `opencode` config above is untouched. See opencode/aidd-cc-v2/index.ts and opencode/launcher/opencode2.
mkdir -p "$(dirname "$OPENCODE_CONFIG")/plugins/aidd-cc-v2"
cp "$REPO_DIR/opencode/aidd-cc-v2/index.ts" "$(dirname "$OPENCODE_CONFIG")/plugins/aidd-cc-v2/index.ts"
echo "  Copied H17 OpenCode 2.x plugin (plugins/aidd-cc-v2/index.ts)"
# Register the plugin directory in the 2.x CLI's own config (~/.opencode-2) so a bare `opencode2` (no guardrails
# launcher) still loads it; review #426 M2. Idempotent: the path is added once, other keys are kept.
OC2_CONFIG="$HOME/.opencode-2/config/opencode/opencode.json"
mkdir -p "$(dirname "$OC2_CONFIG")"
python3 -I - "$OC2_CONFIG" "$(dirname "$OPENCODE_CONFIG")/plugins/aidd-cc-v2" <<'PY_OC2'
import json, os, sys
path, plugin = sys.argv[1], sys.argv[2]
cfg = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
plugins = cfg.get("plugins") if isinstance(cfg.get("plugins"), list) else []
if plugin not in plugins:
    cfg["plugins"] = [*plugins, plugin]
    cfg.setdefault("$schema", "https://opencode.ai/config.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
        fh.write("\n")
PY_OC2
echo "  Registered aidd-cc-v2 in $OC2_CONFIG plugins"
# Pi (@earendil-works/pi-coding-agent) loads extensions from ~/.pi/agent/extensions. The extension is
# deployed only where Pi is already set up (the directory exists); Pi itself is not installed here.
if [ -d "$HOME/.pi/agent/extensions" ]; then
  cp "$REPO_DIR/pi/aidd-cc.ts" "$HOME/.pi/agent/extensions/aidd-cc.ts"
  echo "  Copied H17 Pi extension (~/.pi/agent/extensions/aidd-cc.ts)"
fi
# DeepSeek Harness: dsh/aidd.patch.yml loads the native plugin from ~/.dsh-aidd/pkg/aidd-cc-native.mts. Deployed only
# where the dsh install exists (dsh/launcher/dsh header); until 2026-10-19 this copy was manual, so a fix (#429) could
# sit in develop without reaching dsh.
if [ -d "$HOME/.dsh-aidd/pkg" ]; then
  cp "$REPO_DIR/dsh/aidd-cc-native.mts" "$HOME/.dsh-aidd/pkg/aidd-cc-native.mts"
  echo "  Copied H17 dsh native plugin (~/.dsh-aidd/pkg/aidd-cc-native.mts)"
fi
# H17 report contract (owner decision 2026-10-23): every non-Claude entry gets hooks/lib/aidd_cc_contract.md in the
# instructions it always loads, as a managed block that leaves the owner's own lines alone. Each target is the file the
# tool documents and its loader actually picks (aidd_cc_contract.py `target`):
#   Codex  $CODEX_HOME/AGENTS.md, or a non-empty AGENTS.override.md there;
#   Pi     <agent-dir>: the first existing of AGENTS.override.md / AGENTS.md / AGENTS.MD / CLAUDE.md / CLAUDE.MD;
#   dsh    $DSH_HOME/AGENTS.md (dsh-agent-instructions, in dsh-base; #440 put the run-alone guidance there first);
#   OpenCode 2.x  its own file, listed in the global opencode.json `instructions`: through guardrails the global config
#          DIR is replaced by the profile, but the config FILE is kept via OPENCODE_CONFIG (Codex review r2 P1).
# Cursor has no global rules file, so its sessionStart hook returns the text (Cursor's own exit-status style).
contract_lib="$REPO_DIR/hooks/lib/aidd_cc_contract.py"
contract_install() {
  python3 -I "$contract_lib" install --agent "$1" "$2" | sed 's/^/  H17 report contract /' \
    || echo "  H17 report contract: $2 was refused (its BEGIN/END markers are unbalanced); fix it and rerun" >&2
}
# The same directories the tools and our launchers resolve (Codex review r3 P2): CODEX_HOME, PI_CODING_AGENT_DIR, and
# the opencode2 launcher's XDG_CONFIG_HOME default; through guardrails, keepGlobalConfig() picks opencode.jsonc first.
codex_home="${CODEX_HOME:-$HOME/.codex}"
pi_dir="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
oc2_dir="${XDG_CONFIG_HOME:-$HOME/.opencode-2/config}/opencode"
oc2_cfg="$oc2_dir/opencode.json"; [ -f "$oc2_dir/opencode.jsonc" ] && oc2_cfg="$oc2_dir/opencode.jsonc"
# OPENCODE_CONFIG is NOT consulted here: setup.sh sets it above for the 1.x `opencode`, and the opencode2 launcher
# starts from the user's shell, where it is normally unset (Codex review r5 P2: r4 read it and always chose the 1.x file).
[ -d "$codex_home" ] && contract_install codex "$codex_home/AGENTS.md"
[ -d "$pi_dir" ] && contract_install pi "$pi_dir/AGENTS.md"
[ -d "$HOME/.dsh-aidd" ] && contract_install dsh "$HOME/.dsh-aidd/AGENTS.md"
if [ -d "$oc2_dir" ]; then
  contract_install opencode "$oc2_dir/aidd-h17-contract.md"
  python3 -I "$contract_lib" register-opencode "$oc2_cfg" "$oc2_dir/aidd-h17-contract.md" | sed 's/^/  H17 report contract /' \
    || echo "  H17 report contract: $oc2_cfg was refused (not plain JSON with an instructions list; add $oc2_dir/aidd-h17-contract.md to its instructions by hand)" >&2
fi
# Entry launchers (2026-10-18): `pi` and `dsh` start the agents with the H17 control the way `opencode` does
# (pi/launcher/pi, dsh/launcher/dsh). ~/.local/bin precedes the mise shims on PATH; the old names pi-h17 / dsh-h17
# stay as symlinks for the runbooks of 2026-10-17.
if [ -d "$HOME/.local/bin" ]; then
  cp "$REPO_DIR/pi/launcher/pi" "$HOME/.local/bin/pi" && chmod +x "$HOME/.local/bin/pi"
  cp "$REPO_DIR/dsh/launcher/dsh" "$HOME/.local/bin/dsh" && chmod +x "$HOME/.local/bin/dsh"
  cp "$REPO_DIR/opencode/launcher/opencode2" "$HOME/.local/bin/opencode2" && chmod +x "$HOME/.local/bin/opencode2"
  # The guardrails worktree opencode2 starts by default: created once, detached at the fork's local `origin/dev`, and
  # never moved here (moving it is a delivery step of its own, reviewed like any other change of the guardrails).
  oc_fork="$HOME/Developer/opencode"; oc_pin="$oc_fork/.worktrees/opencode/guardrails-pin"
  if [ -d "$oc_fork/.git" ] && [ ! -e "$oc_pin" ]; then
    if oc_err="$(git -C "$oc_fork" worktree add --detach "$oc_pin" origin/dev 2>&1)"; then
      echo "  Created the opencode2 guardrails worktree at $oc_pin ($(git -C "$oc_pin" rev-parse --short HEAD))"
    else
      echo "  WARNING opencode2: could not create $oc_pin from origin/dev: $oc_err" >&2
      echo "  WARNING opencode2 refuses to start until it exists or OPENCODE_GUARDRAILS_BIN names a guardrails launcher" >&2
    fi
  fi
  # Report what opencode2 will decide about the pinned worktree, so a refusal is seen here and not at the first run.
  if [ -d "$oc_fork/.git" ]; then
    oc_rc=0
    oc_check="$(cd "$(mktemp -d)" && OPENCODE_GUARDRAILS_BIN='' OPENCODE_BIN_PATH=/usr/bin/true AIDD_CC_V2_PLUGIN="$(dirname "$OPENCODE_CONFIG")/plugins/aidd-cc-v2" bash "$HOME/.local/bin/opencode2" --version 2>&1 >/dev/null)" || oc_rc=$?
    if [ "$oc_rc" -eq 0 ]; then echo "  opencode2 accepts the pinned worktree at $oc_pin"
    else echo "  WARNING opencode2 --version exits $oc_rc: $oc_check" >&2; fi
  fi
  ln -sfn "$HOME/.local/bin/pi" "$HOME/.local/bin/pi-h17"; ln -sfn "$HOME/.local/bin/dsh" "$HOME/.local/bin/dsh-h17"
  echo "  Copied H17 launchers (~/.local/bin/pi, ~/.local/bin/dsh, ~/.local/bin/opencode2)"
fi

# 6. Copy scripts
echo "[6/9] Installing scripts..."
mkdir -p "$SCRIPTS_DIR"
for f in "$REPO_DIR"/scripts/*; do
  [ -f "$f" ] && cp "$f" "$SCRIPTS_DIR/"
done
# scripts/lib/* are sourced by the wrappers; the loop above skips directories.
if [ -d "$REPO_DIR/scripts/lib" ]; then
  mkdir -p "$SCRIPTS_DIR/lib"
  cp -R "$REPO_DIR"/scripts/lib/. "$SCRIPTS_DIR/lib/"
  chmod +x "$SCRIPTS_DIR"/lib/*.sh 2>/dev/null || true
  echo "  Copied scripts/lib support scripts"
fi
chmod +x "$SCRIPTS_DIR"/*.sh 2>/dev/null || true
echo "  Copied $( (ls "$REPO_DIR"/scripts/* 2>/dev/null || true) | wc -l | tr -d ' ') script files"
# 6b. Auto-broadcast opt-out per repository (aidd-governance#230 F8): the harness
# plugin broadcast every .md/.sh/.go edit, Claude Code memory paths included.
# A failure here is reported and never stops setup.sh (steps 7-9 must still run; #457 review).
python3 "$REPO_DIR/scripts/apply-auto-broadcast-optout.py" "$REPO_DIR/config/auto-broadcast-optout.json" \
  || echo "  ! auto-broadcast opt-out not fully applied (rc=$?); setup continues" >&2

# 7. Prune retired hooks/scripts + gate state (ADR-006 minimal safety net)
# setup.sh only ever COPIES; nothing else deletes stale deployed files. This
# step is the single mechanism that removes hooks/scripts explicitly retired
# from the repo (per the repo's own hooks/_unused/ and scripts/_unused/
# manifests), and cleans up state owned by the gates we removed. Pruning is
# manifest-based, NOT "delete anything not present in the repo" — a deployed
# file is only removed when its basename is listed in the repo's own
# retirement manifest, so unrelated user- or plugin-provided hooks/scripts
# in $HOOKS_DIR / $SCRIPTS_DIR are never touched. No rule files were retired
# (they were edited in place), so rules are not pruned. Scoped strictly to
# $HOOKS_DIR, $SCRIPTS_DIR, and the named state files below — never touches
# anything else under $HOME.
echo "[7/9] Pruning retired hooks/scripts + gate state (ADR-006)..."

# 7a. Deployed hooks explicitly retired to the repo's hooks/_unused/ manifest
if [ -d "$HOOKS_DIR" ] && [ -d "$REPO_DIR/hooks/_unused" ]; then
  for f in "$REPO_DIR"/hooks/_unused/*.sh "$REPO_DIR"/hooks/_unused/*.py; do
    [ -e "$f" ] || continue
    base=$(basename "$f")
    if [ -e "$HOOKS_DIR/$base" ]; then
      rm -f "$HOOKS_DIR/$base"
      echo "  - pruned hook: $base"
    fi
  done
fi
# gate-modes/ and _unused/ never belong on the deployed side
if [ -d "$HOOKS_DIR" ]; then
  rm -rf "$HOOKS_DIR/gate-modes" "$HOOKS_DIR/_unused" "$HOOKS_DIR/__pycache__"
fi

# 7b. Deployed scripts explicitly retired to the repo's scripts/_unused/ manifest
if [ -d "$SCRIPTS_DIR" ] && [ -d "$REPO_DIR/scripts/_unused" ]; then
  for f in "$REPO_DIR"/scripts/_unused/*; do
    [ -f "$f" ] || continue
    base=$(basename "$f")
    if [ -e "$SCRIPTS_DIR/$base" ]; then
      rm -f "$SCRIPTS_DIR/$base"
      echo "  - pruned script: $base"
    fi
  done
fi

# 7c. Deployed skills retired to skills/_unused/ OR named in RETIRED_SKILLS (R-I4–R-I9)
# setup copies skills/*/; without pruning, retired dirs remain forever under ~/.claude/skills.
RETIRED_SKILLS=(
  senior-architect
  senior-backend
  senior-frontend
  senior-fullstack
  changelog-generator
  git-commit-helper
)
if [ -d "$SKILLS_DIR" ]; then
  if [ -d "$REPO_DIR/skills/_unused" ]; then
    for d in "$REPO_DIR"/skills/_unused/*/; do
      [ -d "$d" ] || continue
      base=$(basename "$d")
      if [ -d "$SKILLS_DIR/$base" ]; then
        rm -rf "${SKILLS_DIR:?}/${base:?}"
        echo "  - pruned skill (manifest): $base"
      fi
    done
  fi
  for base in "${RETIRED_SKILLS[@]}"; do
    if [ -d "$SKILLS_DIR/$base" ]; then
      rm -rf "${SKILLS_DIR:?}/${base:?}"
      echo "  - pruned skill (R-I list): $base"
    fi
  done
fi

# 7d. State owned by retired gates — safe to remove: the gates that wrote
# these files are all deleted, so nothing will recreate or read them.
STATE_DIR="$HOME/.claude/state"
RETIRED_STATE_FILES=(
  "factcheck-status.json"
  "context-budget.json"
  "context-budget-mode.txt"
  "codex-task-gate.json"
  "review-status.json"
  "pr-review-lock.json"
  "pr-review-read.json"
  "pending-review-comments.json"
  "rebase-session.json"
  "pr-gate-diagnostic.log"
  "parallel-team.json"
)
if [ -d "$STATE_DIR" ]; then
  for name in "${RETIRED_STATE_FILES[@]:-}"; do
    [ -z "$name" ] && continue
    if [ -e "$STATE_DIR/$name" ]; then
      rm -f "$STATE_DIR/$name"
      echo "  - pruned state: $name"
    fi
  done
fi

# 8. Sync OpenCode permissions
echo "[8/9] Syncing OpenCode background-safe permissions..."
if [ -f "$OPENCODE_CONFIG" ]; then
  bash "$REPO_DIR/scripts/sync-opencode-background-permissions.sh" "$OPENCODE_CONFIG"
else
  echo "  ↻ OpenCode config not found, skipping sync"
fi

# 9. Install third-party skills
echo "[9/9] Installing third-party dependencies..."

# gstack
# --- ctx7 (Context7 CLI) ---
if ! command -v ctx7 &>/dev/null; then
  echo "  + ctx7 (installing globally)..."
  npm install -g ctx7@0.3.6
  echo "  ✅ ctx7 installed"
else
  echo "  ↻ ctx7 (already installed: $(ctx7 --version 2>/dev/null || echo 'unknown'))"
fi

if [ ! -d "$SKILLS_DIR/gstack" ]; then
  echo "  + gstack (cloning from garrytan/gstack)..."
  git clone https://github.com/garrytan/gstack.git "$SKILLS_DIR/gstack"
  cd "$SKILLS_DIR/gstack" && git checkout f4bbfaa5bdfd2d6ce59541c2145432febde57fed && ./setup  # v0.11.10.0
  ~/.claude/skills/gstack/bin/gstack-config set telemetry off
  cd "$REPO_DIR"
  echo "  ✅ gstack installed (telemetry disabled)"
else
  echo "  ↻ gstack (already installed, run /gstack-upgrade to update)"
fi

# ui-ux-pro-max (uipro-cli) is no longer installed: no agent invoked it in 90 days (2026-12-15 skill slim).

# Skill slim (2026-12-15): archive, never delete, the third-party skills config/skill-slim.json retires in every
# agent's skill directory. Runs after gstack so a reinstall or /gstack-upgrade is slimmed again. A failure is
# reported and never stops setup.sh.
python3 -I "$REPO_DIR/scripts/slim-skills.py" --apply | sed 's/^/  /' \
  || echo "  ! skill slim not applied (rc=$?); run python3 scripts/slim-skills.py to see why" >&2

# Grok Build loads Claude Code's plugin hooks; the harness plugin's Claude-only events, agent handlers and `async`
# are 18 load errors there (2026-12-15). Rebuild the Grok-only copy after every harness install or update.
# ~/.grok/config.toml needs [plugins] enabled += "harness-grok", disabled += "harness" (the script says if not).
if [ -d "$HOME/.grok" ]; then
  python3 -I "$REPO_DIR/scripts/grok-harness-compat.py" --apply | sed 's/^/  grok: /' \
    || echo "  ! grok harness copy not rebuilt (rc=$?); run python3 scripts/grok-harness-compat.py to see why" >&2
fi

# Ensure provider profile directory exists (secrets stay local, never in repo settings.json)
echo ""
echo "Ensuring provider profile directory..."
mkdir -p "$CLAUDE_DIR/providers"
chmod 700 "$CLAUDE_DIR/providers" 2>/dev/null || true
if [ -x "$SCRIPTS_DIR/claude-provider.sh" ]; then
  echo "  Provider switcher: bash ~/.claude/scripts/claude-provider.sh status"
  echo "  Profiles: anthropic (default/subscription) | zai"
  # Non-fatal status for visibility
  bash "$SCRIPTS_DIR/claude-provider.sh" status 2>/dev/null | head -20 || true
else
  echo "  ↻ claude-provider.sh not installed yet"
fi

echo ""
echo "=== Setup Complete ==="
echo "Restart Claude Code to apply changes."
echo ""
echo "Installed: $( (ls -d "$SKILLS_DIR"/*/SKILL.md 2>/dev/null || true) | wc -l | tr -d ' ') skills total"
