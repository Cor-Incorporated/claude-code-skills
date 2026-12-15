#!/usr/bin/env bash
# The 2026-12-15 skill slim (docs/audits/2026-12-15-skill-slim/README.md) is declared in three places that must
# agree: skills/ (what setup.sh deploys), setup.sh RETIRED_SKILLS (older retirements pruned with rm -rf) and
# config/skill-slim.json (every skill the slim retired, archived by scripts/slim-skills.py, never deleted). This pins:
#   1. every repo skill the slim retired is gone from skills/, listed in the manifest's repo-retired group, and not
#      in RETIRED_SKILLS (archive, not rm -rf); no kept skill is in either list, case-insensitively;
#   2. each manifest group names its own target directories (Cursor's skills only in ~/.cursor/skills);
#   3. slim-skills.py: dry-run by default; --apply moves only listed names, only in their group's targets; kept
#      skills are untouched; a symlinked target directory is skipped; a failed move is reported, the rest continue
#      and the run exits 1; a second run is a no-op; a manifest naming a repo-owned skill (any case), a path, a
#      duplicate (any case) or a group without targets is refused with exit 2 before anything moves.
# The suite then runs against mutants (no repo-owned guard, delete instead of move, no per-group targets, a kept skill
# added to RETIRED_SKILLS) and checks each fails on the assertion written for it.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SLIM="${SLIM_SCRIPT:-$ROOT/scripts/slim-skills.py}"
MANIFEST="${SLIM_MANIFEST:-$ROOT/config/skill-slim.json}"
SETUP="${SLIM_SETUP:-$ROOT/setup.sh}"
SB=$(mktemp -d) || exit 1
trap 'chmod -R u+rwx "$SB" 2>/dev/null; rm -rf "$SB"' EXIT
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
lower() { tr '[:upper:]' '[:lower:]'; }

# --- 1. declarations -----------------------------------------------------------------------------------------------
retired_block="$(sed -n '/^RETIRED_SKILLS=(/,/^)/p' "$SETUP" | grep -E '^  [A-Za-z0-9_.-]+$' | tr -d ' ' | lower)"
group() { python3 -I -c 'import json,sys; print("\n".join(json.load(open(sys.argv[1]))["retire"].get(sys.argv[2],{}).get("names",[])))' "$MANIFEST" "$1"; }
all_names="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print("\n".join(n for g in d["retire"].values() for n in g["names"]))' "$MANIFEST" | lower)"
repo_retired="$(group repo-retired)"
for n in "${RETIRED_REPO[@]}"; do
  check "repo skill $n is not deployed (absent from skills/)" test ! -e "$ROOT/skills/$n"
  check "repo skill $n is archived through the manifest's repo-retired group" grep -qx "$n" <<<"$repo_retired"
  check "repo skill $n is not rm -rf'd through RETIRED_SKILLS" bash -c '! grep -qx "$1" <<<"$2"' _ "$n" "$retired_block"
done
for n in "${KEPT[@]}"; do
  k="$(lower <<<"$n")"
  check "kept skill $n is not in the manifest" bash -c '! grep -qx "$1" <<<"$2"' _ "$k" "$all_names"
  check "kept skill $n is not in RETIRED_SKILLS" bash -c '! grep -qx "$1" <<<"$2"' _ "$k" "$retired_block"
done
deployed="$(find "$ROOT/skills" -mindepth 1 -maxdepth 1 -type d ! -name _unused -exec basename {} \; | sort | tr '\n' ' ')"
check "skills/ holds exactly the 10 kept repo skills (got: $deployed)" \
  test "$deployed" = "codex-review file-organizer gws-workspace handover repo-clean review-loop security-review slack-draft test-falsify ui-skills "
targets_of() { python3 -I -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["retire"][sys.argv[2]]["targets"]))' "$MANIFEST" "$1"; }
check "cursor-gcp targets only ~/.cursor/skills" test "$(targets_of cursor-gcp)" = "~/.cursor/skills"
check "gstack targets only ~/.claude/skills" test "$(targets_of gstack)" = "~/.claude/skills"

# --- 2. slim-skills.py on a sandbox HOME ---------------------------------------------------------------------------
H="$SB/home"
mkdir -p "$H/.claude/skills" "$H/.codex/skills" "$H/.cursor/skills" "$SB/shared/skills"
for n in careful wrangler ui-ux-pro-max handover plan; do mkdir -p "$H/.claude/skills/$n" && echo "$n" >"$H/.claude/skills/$n/SKILL.md"; done
for n in basin wrangler careful discover-assets; do mkdir -p "$H/.codex/skills/$n" && echo "$n" >"$H/.codex/skills/$n/SKILL.md"; done
mkdir -p "$H/.cursor/skills/discover-assets"
# ~/.agents is a link to a shared directory: its skills/ must not be emptied through it.
mkdir -p "$SB/shared/skills/basin" && ln -s "$SB/shared" "$H/.agents"
run() { python3 -I "$SLIM" --home "$H" --repo "$ROOT" --manifest "$MANIFEST" --date 20261215 "$@"; }

out="$(run)"; rc=$?
check "dry-run exits 0" test "$rc" -eq 0
check "dry-run moves nothing" test -d "$H/.claude/skills/careful" -a -d "$H/.codex/skills/basin"
check "dry-run reports what it would archive" grep -q "would archive $H/.claude/skills/careful" <<<"$out"

out="$(run --apply)"; rc=$?
A="$H/.claude/skills-archive/20261215"
check "--apply exits 0 when every move succeeds" test "$rc" -eq 0
check "--apply archives a retired gstack skill" test -f "$A/.claude_skills/careful/SKILL.md" -a ! -e "$H/.claude/skills/careful"
check "--apply archives a retired repo skill instead of deleting it" test -f "$A/.claude_skills/plan/SKILL.md"
check "--apply archives a cloudflare skill in Codex's directory" test -f "$A/.codex_skills/basin/SKILL.md"
check "--apply archives the Cursor skill in Cursor's directory" test -d "$A/.cursor_skills/discover-assets"
check "a Cursor-only name in Codex's directory is left alone" test -f "$H/.codex/skills/discover-assets/SKILL.md"
check "a gstack name in Codex's directory is left alone" test -f "$H/.codex/skills/careful/SKILL.md"
check "--apply keeps kept skills (handover, wrangler in both)" \
  test -f "$H/.claude/skills/handover/SKILL.md" -a -f "$H/.claude/skills/wrangler/SKILL.md" -a -f "$H/.codex/skills/wrangler/SKILL.md"
check "a symlinked target directory is skipped and its shared contents stay" test -d "$SB/shared/skills/basin"
check "the skip is reported" grep -q "skipped $H/.agents/skills: $H/.agents is a symlink" <<<"$out"
check "--apply reports the count" grep -q "^5 skills archived from 3 directories, 0 failed (applied)$" <<<"$out"
out="$(run --apply)"; rc=$?
check "a second --apply exits 0 and is a no-op" test "$rc" -eq 0 -a -n "$(grep '^0 skills archived from 0 directories, 0 failed (applied)$' <<<"$out")"

# a failed move: the rest continue, the failure is named, the run exits 1 (root ignores the read-only directory: skip)
if [ "$(id -u)" -ne 0 ]; then
mkdir -p "$H/.claude/skills/blog" "$H/.claude/skills/retro" && chmod 555 "$H/.claude/skills"
mkdir -p "$H/.codex/skills/k2"
out="$(run --apply --date 20261216 2>&1)"; rc=$?
chmod 755 "$H/.claude/skills"
check "a failed move exits 1" test "$rc" -eq 1
check "the failed skill is named" grep -q "failed $H/.claude/skills/blog" <<<"$out"
check "the other directories still move" test -d "$H/.claude/skills-archive/20261216/.codex_skills/k2"
check "the summary counts the failures" grep -q "1 skills archived from 2 directories, 2 failed (applied)" <<<"$out"
fi

refuse() { # $1 = description, $2 = python edit of the manifest dict d, $3 = text the refusal must name
  local bad="$SB/bad.json" rc
  python3 -I -c "import json,sys; d=json.load(open(sys.argv[1])); $2; json.dump(d,open(sys.argv[2],'w'))" "$MANIFEST" "$bad"
  mkdir -p "$H/.claude/skills/wave-report"
  python3 -I "$SLIM" --home "$H" --repo "$ROOT" --manifest "$bad" --date 20261217 --apply >/dev/null 2>"$SB/err"; rc=$?
  check "refused with exit 2: $1" test "$rc" -eq 2
  check "the refusal names it: $1" grep -q "$3" "$SB/err"
  check "nothing moved: $1" test -d "$H/.claude/skills/wave-report" -a ! -e "$H/.claude/skills-archive/20261217"
}
refuse "a repo-owned skill" 'd["retire"]["unmanaged"]["names"].append("handover")' "handover"
refuse "a repo-owned skill in another case" 'd["retire"]["unmanaged"]["names"].append("Handover")' "Handover"
refuse "a path instead of a name" 'd["retire"]["unmanaged"]["names"].append("handover/SKILL.md")' "not one plain directory name"
refuse "a duplicate in another case" 'd["retire"]["unmanaged"]["names"].append("Review")' "listed twice"
refuse "a group without targets" 'd["retire"]["uipro"]["targets"]=[]' "has no targets"
refuse "targets written as a string" 'd["retire"]["uipro"]["targets"]="~/.claude/skills"' "must be a list of strings"
refuse "names written as a string" 'd["retire"]["uipro"]["names"]="plan"' "must be a list of strings"
refuse "a name with a trailing newline" 'd["retire"]["uipro"]["names"].append("wave\nx")' "not one plain directory name"
refuse "a target outside ~/" 'd["retire"]["uipro"]["targets"]=["/tmp/skills"]' "not a directory under"

# --- mutants: each must fail the suite on the assertion written for it ----------------------------------------------
if [ -z "${SLIM_SCRIPT:-}${SLIM_MANIFEST:-}${SLIM_SETUP:-}" ]; then
  mutant() { # $1 = name, $2 = env assignment, $3 = FAIL line that must appear
    local log="$SB/mutant-$1.log"
    env "$2" bash "$0" >"$log" 2>&1
    local rc=$?
    check "mutant $1 fails the suite" test "$rc" -ne 0
    check "mutant $1 fails on: $3" grep -qxF "FAIL: $3" "$log"
  }
  sed 's/            if key in owned:/            if False:/' "$SLIM" >"$SB/no-guard.py"
  mutant no-guard "SLIM_SCRIPT=$SB/no-guard.py" "refused with exit 2: a repo-owned skill"
  sed 's/shutil.move(os.fspath(source), os.fspath(dest))/shutil.rmtree(source)/' "$SLIM" >"$SB/deletes.py"
  sed 's/        if link is not None:/        if False:/' "$SLIM" >"$SB/follows-links.py"
  mutant deletes "SLIM_SCRIPT=$SB/deletes.py" "--apply archives a retired gstack skill"
  mutant follows-links "SLIM_SCRIPT=$SB/follows-links.py" "a symlinked target directory is skipped and its shared contents stay"
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); [g.__setitem__("targets",["~/.claude/skills","~/.codex/skills","~/.config/opencode/skills","~/.agents/skills","~/.cursor/skills"]) for g in d["retire"].values()]; json.dump(d,open(sys.argv[2],"w"))' "$MANIFEST" "$SB/flat.json"
  mutant flat-targets "SLIM_MANIFEST=$SB/flat.json" "a Cursor-only name in Codex's directory is left alone"
  sed 's/^  git-commit-helper$/  git-commit-helper\n  handover/' "$SETUP" >"$SB/setup-mutant.sh"
  mutant kept-in-retired "SLIM_SETUP=$SB/setup-mutant.sh" "kept skill handover is not in RETIRED_SKILLS"
  sed 's/^RETIRED_SKILLS=($/RETIRED_SKILLS=(\n  handover/' "$SETUP" >"$SB/setup-mutant-head.sh"
  mutant kept-at-head "SLIM_SETUP=$SB/setup-mutant-head.sh" "kept skill handover is not in RETIRED_SKILLS"
fi

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
