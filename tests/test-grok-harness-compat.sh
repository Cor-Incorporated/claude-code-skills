#!/usr/bin/env bash
# scripts/grok-harness-compat.py builds ~/.grok/plugins/harness-grok from the installed Claude Code harness plugin so
# Grok loads its hooks without the load errors Claude-only events, `type: "agent"` handlers and `async` cause
# ("Hooks loaded with 18 errors", 2026-12-15). Pinned here on a fixture plugin:
#   1. the filtered hooks.json keeps only Grok's events, `command`/`http` handlers and no `if`, and drops the ignored
#      fields; every other handler is kept unchanged;
#   2. every other entry of the plugin is a link back to the installed one, the manifest is renamed harness-grok, and
#      the original plugin is not touched;
#   3. a re-run rebuilds in place; a destination the script did not write is refused (exit 2); without --apply
#      nothing is written; missing [plugins] config is reported.
# Mutants (no event filter, no type filter) must fail on their own assertions.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="${COMPAT_SCRIPT:-$ROOT/scripts/grok-harness-compat.py}"
SB=$(mktemp -d) || exit 1
trap 'rm -rf "$SB"' EXIT
pass=0
fail=0
check() {
  local desc="$1"
  shift
  if "$@"; then printf 'PASS: %s\n' "$desc"; pass=$((pass + 1)); else printf 'FAIL: %s\n' "$desc"; fail=$((fail + 1)); fi
}

H="$SB/home"
P="$H/.claude/plugins/cache/m/harness/1.0.0"
mkdir -p "$P/.claude-plugin" "$P/.grok-plugin" "$P/hooks" "$P/scripts" "$P/agents" "$H/.grok"
printf '{"name":"harness","version":"1.0.0"}\n' >"$P/.claude-plugin/plugin.json"
printf '{"name":"harness","version":"1.0.0","skills":"../skills/"}\n' >"$P/.grok-plugin/plugin.json"
printf '{}\n' >"$P/.claude-plugin/marketplace.json"
printf 'echo hi\n' >"$P/scripts/run.sh"
printf 'helper\n' >"$P/hooks/helper.sh"
cat >"$P/hooks/hooks.json" <<'JSON'
{"description":"fixture","hooks":{
 "PreToolUse":[{"matcher":"Bash","hooks":[
   {"type":"command","command":"a.sh","timeout":5},
   {"type":"agent","prompt":"review"},
   {"type":"command","command":"b.sh","if":"Bash(git *)"}]}],
 "PostToolUse":[{"matcher":"Write","hooks":[{"type":"command","command":"c.sh","async":true,"statusMessage":"x"}]}],
 "Setup":[{"hooks":[{"type":"command","command":"setup.sh"}]}],
 "WorktreeCreate":[{"hooks":[{"type":"command","command":"wt.sh"}]}],
 "Stop":[{"hooks":[{"type":"http","url":"http://127.0.0.1:1/x"}]}],
 "PreCompact":[{"hooks":[{"type":"agent","prompt":"only agent"}]}]
}}
JSON
printf '{"plugins":{"harness@m":[{"installPath":"%s"}]}}\n' "$P" >"$H/.claude/plugins/installed_plugins.json"
printf '[plugins]\nenabled = ["cloudflare"]\n' >"$H/.grok/config.toml"
run() { python3 -I "$SCRIPT" --home "$H" --plugin harness@m "$@"; }
before="$(cd "$P" && find . -type f -exec shasum {} + | sort | shasum)"

out="$(run)"; rc=$?
D="$H/.grok/plugins/harness-grok"
check "dry-run exits 0 and writes nothing" test "$rc" -eq 0 -a ! -e "$D"
check "dry-run reports the drops" grep -q "drop 2 events, 2 handlers by type, 1 with if; strip fields from 1" <<<"$out"
check "missing config is reported" grep -q 'enabled does not list "harness-grok"' <<<"$out"

out="$(run --apply)"; rc=$?
J="$D/hooks/hooks.json"
q() { python3 -I -c "import json,sys; d=json.load(open(sys.argv[1])); print($1)" "$J"; }
check "--apply exits 0" test "$rc" -eq 0
check "only Grok events remain" test "$(q 'sorted(d["hooks"])')" = "['PostToolUse', 'PreToolUse', 'Stop']"
check "agent handlers are dropped" test "$(q 'sum(h.get("type")=="agent" for g in d["hooks"].values() for x in g for h in x["hooks"])')" = "0"
check "a handler with if is dropped" test "$(q '[h["command"] for h in d["hooks"]["PreToolUse"][0]["hooks"]]')" = "['a.sh']"
check "ignored fields are stripped, the handler kept" test "$(q 'd["hooks"]["PostToolUse"][0]["hooks"][0]')" = "{'type': 'command', 'command': 'c.sh'}"
check "an http handler is kept" test "$(q 'd["hooks"]["Stop"][0]["hooks"][0]["type"]')" = "http"
check "a group left empty is dropped" test "$(q '"PreCompact" in d["hooks"]')" = "False"
check "other top-level keys are kept" test "$(q 'd["description"]')" = "fixture"
check "scripts/ links back to the installed plugin" test "$(readlink "$D/scripts")" = "$P/scripts"
check "other hooks/ files link back" test "$(readlink "$D/hooks/helper.sh")" = "$P/hooks/helper.sh"
check "the manifest is renamed harness-grok" grep -q '"name": "harness-grok"' "$D/.claude-plugin/plugin.json"
check "the Grok manifest Grok reads first is renamed too" grep -q '"name": "harness-grok"' "$D/.grok-plugin/plugin.json"
check "the Grok manifest keeps its other fields" grep -q '"skills": "../skills/"' "$D/.grok-plugin/plugin.json"
check "other manifest files link back" test "$(readlink "$D/.claude-plugin/marketplace.json")" = "$P/.claude-plugin/marketplace.json"
check "the installed plugin is untouched" test "$(cd "$P" && find . -type f -exec shasum {} + | sort | shasum)" = "$before"

out="$(run --apply)"; rc=$?
check "a re-run rebuilds in place" test "$rc" -eq 0 -a -f "$J"
rm -rf "$D" && mkdir -p "$D" && echo mine >"$D/own.txt"
run --apply >/dev/null 2>"$SB/err"; rc=$?
check "a destination it did not write is refused with exit 2" test "$rc" -eq 2 -a -f "$D/own.txt"
rm -rf "$D"
printf '[plugins]\nenabled = ["cloudflare", "harness-grok"]\ndisabled = ["harness"]\n' >"$H/.grok/config.toml"
out="$(run)"
check "a complete config reports nothing" bash -c '! grep -q "^config:" <<<"$1"' _ "$out"

if [ -z "${COMPAT_SCRIPT:-}" ]; then
  mutant() {
    local log="$SB/m-$1.log"
    COMPAT_SCRIPT="$2" bash "$0" >"$log" 2>&1
    local rc=$?
    check "mutant $1 fails the suite" test "$rc" -ne 0
    check "mutant $1 fails on: $3" grep -qF "FAIL: $3" "$log"
  }
  sed 's/        if event not in GROK_EVENTS:/        if False:/' "$SCRIPT" >"$SB/no-events.py"
  mutant no-event-filter "$SB/no-events.py" "only Grok events remain"
  sed 's/                if handler.get("type") not in RUNNABLE:/                if False:/' "$SCRIPT" >"$SB/no-type.py"
  mutant no-type-filter "$SB/no-type.py" "agent handlers are dropped"
  sed 's/^MANIFEST_DIRS = (".grok-plugin", ".claude-plugin")/MANIFEST_DIRS = (".claude-plugin",)/' "$SCRIPT" >"$SB/claude-only.py"
  mutant claude-manifest-only "$SB/claude-only.py" "the Grok manifest Grok reads first is renamed too"
fi

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
