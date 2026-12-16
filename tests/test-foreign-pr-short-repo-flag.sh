#!/usr/bin/env bash
# Explicit foreign pull-request targets must not proceed without confirmation.
#
# gh treats -R, -R=value, -Rvalue, a leading -R, and -R placed between `pr` and
# the subcommand as the same repository override as --repo. The last explicit
# flag wins. With no flag, a leading GH_REPO= assignment is that override, and
# a pull-request URL selects its own repository. These cases drive the real
# Cursor, Claude Code, and Codex guards. A foreign effective owner must come
# back as a hold (ask or deny). A same-owner override, or no explicit target,
# must come back as no objection.
#
# The assertions are the decision, not a message string. They fail while a
# foreign -R / GH_REPO / URL target is treated as no objection.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SB="$(mktemp -d)"
FIX="$SB/repo"
export AIDD_LEDGER_SOURCE=test
export HOME="$SB"

git init -q "$FIX"
git -C "$FIX" symbolic-ref HEAD refs/heads/feat/short-repo
git -C "$FIX" -c user.email=test@example.invalid -c user.name=test \
  commit -q --allow-empty -m init
git -C "$FIX" remote add origin git@github.com:Cor-Incorporated/claude-code-skills.git

SAME="Cor-Incorporated/phase15-self"
FOREIGN="anomalyco/opencode"
fail=0
pass=0

# hold: the guard requires confirmation or refuses the command.
# proceed: the guard returns no objection (Cursor/Codex `{}`, Claude exit 0
# with no ask/deny decision).
classify() {
  local kind="$1" out="$2" rc="$3"
  if [[ "$rc" -eq 2 ]]; then
    printf 'hold\n'
    return
  fi
  if printf '%s' "$out" | jq -e '
    (.permission == "ask" or .permission == "deny")
    or (.hookSpecificOutput.permissionDecision == "ask"
        or .hookSpecificOutput.permissionDecision == "deny")
  ' >/dev/null 2>&1; then
    printf 'hold\n'
    return
  fi
  if [[ "$kind" == "cursor" || "$kind" == "codex" ]]; then
    if [[ "$out" == "{}" || "$out" == $'{}\n' ]]; then
      printf 'proceed\n'
      return
    fi
  fi
  if [[ "$rc" -eq 0 && -z "$out" ]]; then
    printf 'proceed\n'
    return
  fi
  printf 'unexpected\n'
}

run_case() {
  local kind="$1" hook="$2" expected="$3" label="$4" cmd="$5"
  local payload out rc actual
  if [[ "$kind" == "claude" ]]; then
    payload=$(jq -nc --arg command "$cmd" '{tool_name:"Bash",tool_input:{command:$command}}')
  else
    payload=$(jq -nc --arg command "$cmd" '{command:$command}')
  fi
  rc=0
  out=$(printf '%s' "$payload" | (cd "$FIX" && bash "$hook" 2>/dev/null)) || rc=$?
  actual=$(classify "$kind" "$out" "$rc")
  if [[ "$actual" == "$expected" ]]; then
    pass=$((pass + 1))
    printf 'PASS\t%s\t%s\t%s\n' "$kind" "$expected" "$label"
  else
    fail=$((fail + 1))
    printf 'FAIL\t%s\texpected=%s\tactual=%s\trc=%s\t%s\n' \
      "$kind" "$expected" "$actual" "$rc" "$label" >&2
    printf '      cmd=%s\n' "$cmd" >&2
    printf '      out=%s\n' "$out" >&2
  fi
}

# expected|label|command
# hold = gh's effective repository owner differs from origin.
# proceed = effective owner matches origin, or the command names no explicit target.
CASES=$(cat <<EOF
hold|merge trailing -R|gh pr merge 7 -R ${FOREIGN} --merge
hold|create trailing -R|gh pr create -R ${FOREIGN} --title t --body b
hold|merge leading -R|gh -R ${FOREIGN} pr merge 7 --merge
hold|create leading -R|gh -R ${FOREIGN} pr create --title t --body b
hold|merge -R between pr and subcommand|gh pr -R ${FOREIGN} merge 7 --merge
hold|create -R between pr and subcommand|gh pr -R ${FOREIGN} create --title t --body b
hold|merge -R=value|gh pr merge 7 -R=${FOREIGN} --merge
hold|create -R=value|gh pr create -R=${FOREIGN} --title t --body b
hold|merge attached -Rvalue|gh pr merge 7 -R${FOREIGN} --merge
hold|create attached -Rvalue|gh pr create -R${FOREIGN} --title t --body b
hold|merge quoted -R|gh pr merge 7 '-R' '${FOREIGN}' --merge
hold|merge last flag is foreign -R|gh pr merge 7 --repo ${SAME} -R ${FOREIGN} --merge
hold|create last flag is foreign -R|gh pr create --repo ${SAME} -R ${FOREIGN} --title t --body b
hold|merge chained then -R|true && gh pr merge 7 -R ${FOREIGN} --merge
hold|merge GH_REPO assignment|GH_REPO=${FOREIGN} gh pr merge 7 --merge
hold|create GH_REPO assignment|GH_REPO=${FOREIGN} gh pr create --title t --body b
hold|merge pull request URL|gh pr merge https://github.com/${FOREIGN}/pull/7 --merge
hold|create long --repo control|gh pr create --repo ${FOREIGN} --title t --body b
hold|merge long --repo= control|gh pr merge 7 --repo=${FOREIGN} --merge
proceed|merge same-owner -R|gh pr merge 7 -R ${SAME} --merge
proceed|create same-owner -R=|gh pr create -R=${SAME} --title t --body b
proceed|merge same-owner case fold|gh pr merge 7 -R cor-incorporated/another-repo --merge
proceed|merge long same-owner --repo|gh pr merge 7 --repo ${SAME} --merge
proceed|merge no explicit target|gh pr merge 7 --merge
proceed|create no explicit target|gh pr create --title t --body b
proceed|merge last flag is same-owner --repo|gh pr merge 7 -R ${FOREIGN} --repo ${SAME} --merge
proceed|merge GH_REPO overridden by same-owner -R|GH_REPO=${FOREIGN} gh pr merge 7 -R ${SAME} --merge
proceed|merge same-owner pull request URL|gh pr merge https://github.com/${SAME}/pull/7 --merge
EOF
)

hooks=(
  "cursor|$ROOT/hooks/cursor/git-guard.sh"
  "claude|$ROOT/hooks/protect-branches.sh"
  "codex|$ROOT/hooks/codex/protect-branches-codex.sh"
)

for spec in "${hooks[@]}"; do
  kind="${spec%%|*}"
  hook="${spec#*|}"
  while IFS='|' read -r expected label cmd; do
    [[ -n "$expected" ]] || continue
    run_case "$kind" "$hook" "$expected" "$label" "$cmd"
  done <<EOF
$CASES
EOF
done

printf 'foreign-pr-short-repo pass=%s fail=%s\n' "$pass" "$fail"
if [[ "$fail" -ne 0 ]]; then
  exit 1
fi
