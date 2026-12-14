#!/usr/bin/env bash
# The 2026-12-15 skill slim (docs/audits/2026-12-15-skill-slim/README.md) is declared in three places that must
# agree: skills/ (what setup.sh deploys), setup.sh RETIRED_SKILLS (repo skills pruned from ~/.claude/skills), and
# config/skill-slim.json (third-party skills scripts/slim-skills.py archives in every agent's directory). This pins:
#   1. every repo skill the slim retired is gone from skills/ and listed in RETIRED_SKILLS;
#   2. the manifest names no repo-owned skill and no skill the audit kept;
#   3. slim-skills.py is dry-run by default, archives (moves, never deletes) only listed names with --apply, leaves
#      kept skills alone, is idempotent, and refuses a manifest that names a repo-owned skill before moving anything.
# The script is also run against mutants (no repo-owned guard, delete instead of move) to show the checks catch them.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SLIM="${SLIM_SCRIPT:-$ROOT/scripts/slim-skills.py}"
MANIFEST="$ROOT/config/skill-slim.json"
SB=$(mktemp -d) || exit 1
trap 'rm -rf "$SB"' EXIT
pass=0
fail=0

check() {
  local desc="$1"
  shift
  if "$@"; then
    printf 'PASS: %s\n' "$desc"
    pass=$((pass + 1))
  else
    printf 'FAIL: %s\n' "$desc"
    fail=$((fail + 1))
  fi
}

RETIRED_REPO=(adk-engineer agent-orchestrator brainstorming bugfix classify-review code-reviewer context7-skills
  developer-growth-analysis gcp-deploy-guardian modern-architecture plan skill-creator supabase-nextjs-debugger
  tdd-workflow ui-design-system ux-researcher-designer)
KEPT=(codex-review file-organizer gws-workspace handover repo-clean review-loop security-review slack-draft test-falsify
  ui-skills gstack _gstack-command gstack-upgrade browse make-pdf office-hours ship cloudflare wrangler
  workers-best-practices durable-objects tdd e2e git-conventions)

# --- 1. repo skills ----------------------------------------------------------------------------------------------
retired_block="$(sed -n '/^RETIRED_SKILLS=(/,/^)/p' "$ROOT/setup.sh")"
for n in "${RETIRED_REPO[@]}"; do
  check "repo skill $n is not deployed (absent from skills/)" test ! -e "$ROOT/skills/$n"
  check "repo skill $n is pruned by setup.sh RETIRED_SKILLS" grep -qx "  $n" <<<"$retired_block"
done
deployed="$(find "$ROOT/skills" -mindepth 1 -maxdepth 1 -type d ! -name _unused -exec basename {} \; | sort | tr '\n' ' ')"
check "skills/ holds exactly the 10 kept repo skills (got: $deployed)" \
  test "$deployed" = "codex-review file-organizer gws-workspace handover repo-clean review-loop security-review slack-draft test-falsify ui-skills "

# --- 2. manifest -------------------------------------------------------------------------------------------------
names="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print("\n".join(n for g in d["retire"].values() for n in g["names"]))' "$MANIFEST")"
check "manifest parses and lists names" test -n "$names"
for n in "${KEPT[@]}"; do
  check "manifest does not retire kept skill $n" bash -c '! grep -qx "$1" <<<"$2"' _ "$n" "$names"
done

# --- 3. slim-skills.py behaviour on a sandbox HOME ---------------------------------------------------------------
H="$SB/home"
mkdir -p "$H/.claude/skills" "$H/.codex/skills" "$H/.cursor/skills"
for n in careful wrangler ui-ux-pro-max handover; do mkdir -p "$H/.claude/skills/$n" && echo "$n" >"$H/.claude/skills/$n/SKILL.md"; done
for n in basin wrangler; do mkdir -p "$H/.codex/skills/$n" && echo "$n" >"$H/.codex/skills/$n/SKILL.md"; done
mkdir -p "$H/.cursor/skills/discover-assets"
run() { python3 -I "$SLIM" --home "$H" --repo "$ROOT" --manifest "$MANIFEST" --date 20261215 "$@"; }

out="$(run)"
check "dry-run exits 0 and moves nothing" test -d "$H/.claude/skills/careful" -a -d "$H/.codex/skills/basin"
check "dry-run reports what it would archive" grep -q "would archive $H/.claude/skills/careful" <<<"$out"

out="$(run --apply)"
A="$H/.claude/skills-archive/20261215"
check "--apply archives a retired gstack skill" test -f "$A/.claude_skills/careful/SKILL.md" -a ! -e "$H/.claude/skills/careful"
check "--apply archives a retired skill in another agent's directory" test -f "$A/.codex_skills/basin/SKILL.md"
check "--apply archives the cursor skill" test -d "$A/.cursor_skills/discover-assets"
check "--apply keeps kept skills (handover, wrangler in both)" \
  test -f "$H/.claude/skills/handover/SKILL.md" -a -f "$H/.claude/skills/wrangler/SKILL.md" -a -f "$H/.codex/skills/wrangler/SKILL.md"
check "--apply reports a count" grep -q "^4 skills archived from 3 directories (applied)$" <<<"$out"
out="$(run --apply)"
check "a second --apply is a no-op" grep -q "^0 skills archived from 0 directories (applied)$" <<<"$out"

bad="$SB/bad.json"
python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); d["retire"]["unmanaged"]["names"].append("handover"); json.dump(d,open(sys.argv[2],"w"))' "$MANIFEST" "$bad"
mkdir -p "$H/.claude/skills/blog"
python3 -I "$SLIM" --home "$H" --repo "$ROOT" --manifest "$bad" --date 20261216 --apply >/dev/null 2>"$SB/err"
rc=$?
check "a manifest naming a repo-owned skill is refused with exit 2" test "$rc" -eq 2
check "the refusal names the skill" grep -q "handover" "$SB/err"
check "nothing moved when refused" test -d "$H/.claude/skills/blog" -a -d "$H/.claude/skills/handover"

# --- mutants: the checks above must catch a script without the guard or one that deletes ------------------------
if [ -z "${SLIM_SCRIPT:-}" ]; then
  m1="$SB/no-guard.py"
  sed 's/owned = sorted(n for n in names if (args.repo \/ "skills" \/ n).is_dir())/owned = []/' "$SLIM" >"$m1"
  m2="$SB/deletes.py"
  sed 's/shutil.move(os.fspath(source), os.fspath(dest))/shutil.rmtree(source)/' "$SLIM" >"$m2"
  for m in "$m1" "$m2"; do
    check "mutant $(basename "$m") differs from the script" bash -c '! cmp -s "$1" "$2"' _ "$SLIM" "$m"
    if SLIM_SCRIPT="$m" bash "$0" >/dev/null 2>&1; then
      check "the suite fails against mutant $(basename "$m")" false
    else
      check "the suite fails against mutant $(basename "$m")" true
    fi
  done
fi

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
