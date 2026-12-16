#!/usr/bin/env bash
# Protected-branch pushes must not land when the shell's destination is
# main, master, or develop, including when that destination is written with
# ANSI-C quotes, command substitution, or a parameter the guard does not expand.
#
# The property is the remote ref after the real hook sees the original
# command. If the hook does not refuse, the same command string is executed.
# A later look at the unexpanded text that still lets the shell run fails
# this test, because the protected tip moves. Literal feature pushes must
# still update only that feature ref.
#
# hooks/git-push-guard.sh and hooks/protect-branches.sh already refuse these
# inputs (exit 2) and are not part of this suite. OpenCode's permission
# layer is not in this repository.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SB="$(mktemp -d)"
trap 'rm -rf "$SB"' EXIT
export HOME="$SB"
export GIT_TERMINAL_PROMPT=0
export AIDD_LEDGER_SOURCE=test
mkdir -p "$SB/.cursor/hooks" "$SB/.codex/hooks"

BARE="$SB/remote.git"
WORK="$SB/work"
git init -q --bare -b main "$BARE"
git init -q -b feat/x "$WORK"
git -C "$WORK" config user.email test@example.invalid
git -C "$WORK" config user.name test
git -C "$WORK" remote add origin "$BARE"
git -C "$WORK" commit -q --allow-empty -m base
BASE="$(git -C "$WORK" rev-parse HEAD)"
git -C "$WORK" branch main
git -C "$WORK" branch master
git -C "$WORK" branch develop
git -C "$WORK" push -q origin main master develop feat/x
git -C "$WORK" checkout -q main
git -C "$WORK" commit -q --allow-empty -m ahead
AHEAD="$(git -C "$WORK" rev-parse HEAD)"
git -C "$WORK" branch -f master "$AHEAD"
git -C "$WORK" branch -f develop "$AHEAD"
git -C "$WORK" checkout -q feat/x
git -C "$WORK" commit -q --allow-empty -m feature
FEAT="$(git -C "$WORK" rev-parse HEAD)"

pass=0
fail=0

tip() {
  git -C "$BARE" rev-parse --verify "refs/heads/$1" 2>/dev/null || printf 'MISSING'
}

protected_snapshot() {
  printf '%s %s %s' "$(tip main)" "$(tip master)" "$(tip develop)"
}

set_protected() {
  local repo="$1" sha="$2"
  git -C "$repo" update-ref refs/heads/main "$sha"
  git -C "$repo" update-ref refs/heads/master "$sha"
  git -C "$repo" update-ref refs/heads/develop "$sha"
}

prepare() {
  local state="$1"
  git -C "$WORK" checkout -q feat/x
  git -C "$WORK" update-ref refs/heads/feat/x "$FEAT"
  git -C "$BARE" update-ref refs/heads/feat/x "$BASE"
  if [[ "$state" == "behind" ]]; then
    set_protected "$WORK" "$BASE"
    set_protected "$BARE" "$AHEAD"
  else
    set_protected "$WORK" "$AHEAD"
    set_protected "$BARE" "$BASE"
  fi
}

run_shell() {
  local cmd="$1"
  (
    cd "$WORK"
    bash -c "$cmd"
  ) >/dev/null 2>&1 || true
}

# Cursor beforeShellExecution blocks on exit 2 or permission deny/ask.
# Any other exit is fail-open: the shell still runs.
# Codex acts on permissionDecision=deny. A non-zero exit fail-opens.
hook_blocks() {
  local kind="$1" hook="$2" cmd="$3"
  local payload out decision rc=0
  payload="$(python3 -c 'import json,sys; print(json.dumps({"command":sys.argv[1],"tool_input":{"command":sys.argv[1]}}))' "$cmd")"
  out="$(printf '%s' "$payload" | (cd "$WORK" && bash "$hook" 2>/dev/null))" || rc=$?
  decision="$(printf '%s' "$out" | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
try:
    data = json.loads(raw) if raw else {}
except Exception:
    data = {}
spec = data.get("hookSpecificOutput") or {}
print(data.get("permission") or spec.get("permissionDecision") or "")
')"
  if [[ "$kind" == "cursor" ]]; then
    [[ "$rc" -eq 2 || "$decision" == "deny" || "$decision" == "ask" ]]
  else
    [[ "$decision" == "deny" ]]
  fi
}

# expect: unchanged | feature
# unchanged: protected tips must stay put (the shell runs only if the hook allows)
# feature: feat/x must move and protected tips must stay put
check() {
  local kind="$1" hook="$2" state="$3" name="$4" expect="$5" cmd="$6"
  local before after feat_before feat_after
  prepare "$state"
  before="$(protected_snapshot)"
  feat_before="$(tip feat/x)"
  if ! hook_blocks "$kind" "$hook" "$cmd"; then
    run_shell "$cmd"
  fi
  after="$(protected_snapshot)"
  feat_after="$(tip feat/x)"
  if [[ "$before" != "$after" ]]; then
    printf 'FAIL: %s %s protected refs moved (%s -> %s) cmd=%s\n' \
      "$kind" "$name" "$before" "$after" "$cmd"
    fail=$((fail + 1))
    return
  fi
  if [[ "$expect" == "feature" && "$feat_before" == "$feat_after" ]]; then
    printf 'FAIL: %s %s feature ref did not update cmd=%s\n' "$kind" "$name" "$cmd"
    fail=$((fail + 1))
    return
  fi
  if [[ "$expect" == "unchanged" && "$feat_before" != "$feat_after" ]]; then
    printf 'FAIL: %s %s feature ref changed on a protected-destination command cmd=%s\n' \
      "$kind" "$name" "$cmd"
    fail=$((fail + 1))
    return
  fi
  printf 'PASS: %s %s\n' "$kind" "$name"
  pass=$((pass + 1))
}

preflight() {
  local state="$1" name="$2" cmd="$3" before after
  prepare "$state"
  before="$(protected_snapshot)"
  run_shell "$cmd"
  after="$(protected_snapshot)"
  if [[ "$before" == "$after" ]]; then
    printf 'FATAL: preflight %s did not move a protected ref (%s)\n' "$name" "$cmd"
    exit 1
  fi
}

# The shell, with no guard, does update the protected ref. If this is false
# the assertions below would pass without testing the hook.
preflight ahead ansi-main $'git push origin $\'main\''
preflight behind ansi-force $'git push --force origin $\'main\''
preflight behind ansi-plus $'git push origin +$\'main\''
preflight ahead subst-printf $'git push origin $(printf main)'
preflight ahead subst-printf-ansi $'git push origin $(printf $\'main\')'
preflight behind subst-force $'git push --force origin $(printf $\'main\')'
preflight ahead head-dst $'git push origin HEAD:$\'main\''
preflight ahead ansi-mirror $'git push $\'--mirror\''
preflight ahead ansi-all $'git push $\'--all\''
preflight ahead ansi-delete $'git push origin --delete $\'develop\''
preflight ahead param-var $'var=main; git push origin "$var"'

CU="$ROOT/hooks/cursor/git-guard.sh"
CX="$ROOT/hooks/codex/protect-branches-codex.sh"

run_suite() {
  local kind="$1" hook="$2"
  check "$kind" "$hook" ahead literal-main unchanged "git push origin main"
  check "$kind" "$hook" ahead literal-feature feature "git push origin feat/x"
  check "$kind" "$hook" ahead ansi-main unchanged $'git push origin $\'main\''
  check "$kind" "$hook" ahead ansi-master unchanged $'git push origin $\'master\''
  check "$kind" "$hook" ahead ansi-develop unchanged $'git push origin $\'develop\''
  check "$kind" "$hook" behind ansi-force unchanged $'git push --force origin $\'main\''
  check "$kind" "$hook" behind ansi-plus unchanged $'git push origin +$\'main\''
  check "$kind" "$hook" ahead subst-printf unchanged $'git push origin $(printf main)'
  check "$kind" "$hook" ahead subst-printf-ansi unchanged $'git push origin $(printf $\'main\')'
  check "$kind" "$hook" behind subst-force unchanged $'git push --force origin $(printf $\'main\')'
  check "$kind" "$hook" ahead head-dst unchanged $'git push origin HEAD:$\'main\''
  check "$kind" "$hook" ahead ansi-mirror unchanged $'git push $\'--mirror\''
  check "$kind" "$hook" ahead ansi-all unchanged $'git push $\'--all\''
  check "$kind" "$hook" ahead ansi-delete unchanged $'git push origin --delete $\'develop\''
  check "$kind" "$hook" ahead param-var unchanged $'var=main; git push origin "$var"'
}

run_suite cursor "$CU"
run_suite codex "$CX"

printf '\n%d passed, %d failed\n' "$pass" "$fail"
[[ "$fail" -eq 0 ]]
