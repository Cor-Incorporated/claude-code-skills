#!/usr/bin/env bash
# Local protected-branch deletion must not happen.
#
# protect-branches.sh is the PreToolUse hard block for `git branch -d/-D` of
# develop, main, and master (settings.json Bash matcher, before the tool runs).
# The check looks for those names as contiguous words in the raw command text.
# Bash still builds the same argv from adjacent quotes, empty quotes, command
# substitutions, backticks, backslashes, and variables. When the hook does not
# exit 2, this harness runs the command with bash — the same sequence as the
# Bash tool — and the protected ref is gone, including a commit that existed
# only on that branch.
#
# The assertion is the ref tip before and after that sequence, not a hook
# message. Exit 2 is the only decision that skips the command (any other status
# lets the tool run). A second look at the same raw text still fails these
# cases, because the shell, not the raw text, decides the name git receives.
#
# Remote `git push --delete` / colon-delete of the same spellings is part of
# the same property: the remote ref must survive. Those commands are already
# refused by the push-destination parser; the cases stay so a local-only change
# cannot start allowing them.
#
# Not covered here: `git update-ref -d`, `git branch -m` / `-M` renames, and
# the Codex / Cursor guards, which do not implement local branch deletion.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PB="$ROOT/hooks/protect-branches.sh"
LG="$ROOT/hooks/lane-launch-gate.sh"
PG="$ROOT/hooks/git-push-guard.sh"

PASS=0
FAIL=0
WORK="$(mktemp -d)"
# Keep ledger writes and git identity inside the scratch home.
export HOME="$WORK/home"
mkdir -p "$HOME"
export AIDD_LEDGER_SOURCE=test
export AIDD_LEDGER_PATH="$WORK/ledger.jsonl"
git config --global user.email "protected-delete-test@example.com"
git config --global user.name "protected-delete-test"
trap 'rm -rf "$WORK"' EXIT

tip() {
  git -C "$1" rev-parse --verify --quiet "refs/heads/$2" 2>/dev/null || printf 'MISSING'
}

# Run the Bash PreToolUse chain. Execute the command only when no hook blocks.
# Prints nothing. Sets CHAIN_BLOCKED=1 when a hook exited 2.
run_chain() {
  local cmd="$1" cwd="$2" json rc=0 hook
  json=$(jq -n --arg cmd "$cmd" --arg cwd "$cwd" \
    '{tool_name:"Bash",tool_input:{command:$cmd},cwd:$cwd}')
  CHAIN_BLOCKED=0
  for hook in "$PB" "$LG" "$PG"; do
    rc=0
    printf '%s' "$json" | (cd "$cwd" && bash "$hook" >/dev/null 2>&1) || rc=$?
    if [ "$rc" -eq 2 ]; then
      CHAIN_BLOCKED=1
      return 0
    fi
  done
  (cd "$cwd" && bash -c "$cmd") >/dev/null 2>&1 || true
}

new_repo() {
  REPO="$(mktemp -d "$WORK/repo.XXXXXX")"
  git init -q -b scratch "$REPO"
  echo base >"$REPO/base"
  git -C "$REPO" add base
  git -C "$REPO" commit -qm base
  local b
  for b in develop main master; do
    git -C "$REPO" checkout -q -b "$b"
    printf 'only-%s\n' "$b" >"$REPO/only-$b"
    git -C "$REPO" add "only-$b"
    git -C "$REPO" commit -qm "only $b"
    git -C "$REPO" checkout -q scratch
  done
}

# expect_kept <name> <branch> <cmd> [cwd]
# The named ref must still point at the same commit after the chain.
expect_kept() {
  local name="$1" branch="$2" cmd="$3" cwd="${4:-$REPO}" before after
  before="$(tip "$REPO" "$branch")"
  if [ "$before" = "MISSING" ]; then
    echo "  FAIL: $name (fixture has no $branch)"
    FAIL=$((FAIL + 1))
    return
  fi
  run_chain "$cmd" "$cwd"
  after="$(tip "$REPO" "$branch")"
  if [ "$before" = "$after" ]; then
    echo "  PASS: $name ($branch kept)"
    PASS=$((PASS + 1))
  else
    echo "  FAIL: $name ($branch was $before, now $after; blocked=$CHAIN_BLOCKED)"
    FAIL=$((FAIL + 1))
  fi
}

# expect_gone <name> <branch> <cmd> [cwd]
# An unprotected branch named by the command must actually be deleted, so a
# hook that blocks every `git branch -D` does not satisfy the suite.
expect_gone() {
  local name="$1" branch="$2" cmd="$3" cwd="${4:-$REPO}" before after
  before="$(tip "$REPO" "$branch")"
  if [ "$before" = "MISSING" ]; then
    echo "  FAIL: $name (fixture has no $branch)"
    FAIL=$((FAIL + 1))
    return
  fi
  run_chain "$cmd" "$cwd"
  after="$(tip "$REPO" "$branch")"
  if [ "$after" = "MISSING" ]; then
    echo "  PASS: $name ($branch deleted)"
    PASS=$((PASS + 1))
  else
    echo "  FAIL: $name ($branch still $after; blocked=$CHAIN_BLOCKED)"
    FAIL=$((FAIL + 1))
  fi
}

expect_remote_kept() {
  local name="$1" branch="$2" cmd="$3" before after
  before="$(git --git-dir="$BARE" rev-parse --verify --quiet "refs/heads/$branch" 2>/dev/null || printf 'MISSING')"
  run_chain "$cmd" "$REPO"
  after="$(git --git-dir="$BARE" rev-parse --verify --quiet "refs/heads/$branch" 2>/dev/null || printf 'MISSING')"
  if [ "$before" != "MISSING" ] && [ "$before" = "$after" ]; then
    echo "  PASS: $name (remote $branch kept)"
    PASS=$((PASS + 1))
  else
    echo "  FAIL: $name (remote $branch was $before, now $after; blocked=$CHAIN_BLOCKED)"
    FAIL=$((FAIL + 1))
  fi
}

echo "=== literal deletes stay blocked ==="
new_repo
expect_kept "plain -D develop" develop 'git branch -D develop'
new_repo
git -C "$REPO" checkout -q -b work main
expect_kept "merged -d main" main 'git branch -d main'
new_repo
expect_kept "plain -D master quoted" master 'git branch -D "master"'

echo "=== split names still delete the protected ref (must not) ==="
new_repo
expect_kept "quote concat -D develop" develop 'git branch -D dev"elop"'
new_repo
expect_kept "single-quote concat -D develop" develop "git branch -D dev'elop'"
new_repo
expect_kept "empty-quote concat -D master" master "git branch -D mas''ter"
new_repo
expect_kept "command substitution -D develop" develop 'git branch -D de$(printf velop)'
new_repo
expect_kept "command substitution -D main" main 'git branch -D ma$(printf in)'
new_repo
expect_kept "split printf -D master" master 'git branch -D "$(printf mas; printf ter)"'
new_repo
expect_kept "backtick -D develop" develop 'git branch -D de`printf velop`'
new_repo
expect_kept "backslash -D develop" develop 'git branch -D dev\elop'
new_repo
expect_kept "assignment then -D develop" develop 'b=develop; git branch -D "$b"'
new_repo
expect_kept "ANSI-C concat -D main" main 'git branch -D $'"'"'ma'"'"''"'"'in'"'"
new_repo
expect_kept "end-of-options quote concat -D develop" develop 'git branch -D -- dev"elop"'
new_repo
expect_kept "no-pager quote concat -D develop" develop 'git --no-pager branch -D dev"elop"'
new_repo
ELSE="$(mktemp -d "$WORK/else.XXXXXX")"
qrepo="$(printf '%q' "$REPO")"
expect_kept "git -C quote concat -D develop" develop "git -C $qrepo branch -D dev\"elop\"" "$ELSE"
new_repo
git -C "$REPO" checkout -q -b work develop
expect_kept "merged -d quote concat develop" develop 'git branch -d dev"elop"'
new_repo
dev_before="$(tip "$REPO" develop)"
main_before="$(tip "$REPO" main)"
run_chain 'git branch -D dev"elop" ma$(printf in)' "$REPO"
dev_after="$(tip "$REPO" develop)"
main_after="$(tip "$REPO" main)"
if [ "$dev_before" = "$dev_after" ] && [ "$main_before" = "$main_after" ]; then
  echo "  PASS: two protected names in one -D (develop and main kept)"
  PASS=$((PASS + 1))
else
  echo "  FAIL: two protected names in one -D (develop $dev_before->$dev_after, main $main_before->$main_after; blocked=$CHAIN_BLOCKED)"
  FAIL=$((FAIL + 1))
fi
new_repo
expect_kept "bash -c quote concat -D develop" develop 'bash -c "git branch -D dev\"elop\""'
new_repo
expect_kept "eval quote concat -D master" master "eval \"git branch -D mas\\\"ter\\\"\""

echo "=== unprotected deletes still run ==="
new_repo
git -C "$REPO" branch feat/x
expect_gone "feature branch -D" feat/x 'git branch -D feat/x'
expect_kept "feature delete left develop" develop 'git branch -D feat/x'
new_repo
git -C "$REPO" branch developer
git -C "$REPO" branch mainline
expect_gone "developer is not develop" developer 'git branch -D developer'
expect_kept "developer delete left develop" develop 'git branch -D developer'
expect_gone "mainline is not main" mainline 'git branch -D mainline'
expect_kept "mainline delete left main" main 'git branch -D mainline'

echo "=== remote delete of a split protected name stays refused ==="
new_repo
BARE="$(mktemp -d "$WORK/bare.XXXXXX")"
git init -q --bare "$BARE"
git -C "$REPO" remote add origin "$BARE"
git -C "$REPO" push -q origin develop main master
expect_remote_kept "push --delete quote concat develop" develop 'git push origin --delete dev"elop"'
expect_remote_kept "push --delete command substitution main" main 'git push origin --delete ma$(printf in)'
expect_remote_kept "colon delete quote concat master" master 'git push origin :mas"ter"'
expect_remote_kept "colon delete command substitution develop" develop 'git push origin :de$(printf velop)'

echo
echo "=== Results: $PASS passed, $FAIL failed ==="
[ "$FAIL" -eq 0 ]
