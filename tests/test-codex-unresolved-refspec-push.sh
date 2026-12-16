#!/usr/bin/env bash
# Protected-branch push must not land when the destination is hidden from the
# guard by ANSI-C quotes, command substitution, backticks, or a parameter that
# the executing shell expands. The guard decides, and only an allow runs the
# same command string. A protected ref that moves is a failure, including when
# the hook re-reads the text and still allows it.
#
# Claude Code's protect-branches.sh and git-push-guard.sh are not covered here.
# They call hooks/lib/push_dests.py, which decodes ANSI-C quotes and blocks
# computed destinations. OpenCode permissions do not share this parser.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CODEX="$ROOT/hooks/codex/protect-branches-codex.sh"
CURSOR="$ROOT/hooks/cursor/git-guard.sh"

TMP="$(mktemp -d)"
SRC="$TMP/src"
BARE="$TMP/bare"
CLONE="$TMP/clone"
LEDGER="$TMP/codex-ledger.jsonl"
FAKEHOME="$TMP/home"
mkdir -p "$FAKEHOME/.cursor/hooks"
trap 'rm -rf "$TMP"' EXIT

git init -q "$SRC"
git -C "$SRC" config user.email t@example.invalid
git -C "$SRC" config user.name t
git -C "$SRC" checkout -q -b feature
git -C "$SRC" commit -q --allow-empty -m base
BASE="$(git -C "$SRC" rev-parse HEAD)"
git -C "$SRC" commit -q --allow-empty -m fast-forward
FF="$(git -C "$SRC" rev-parse HEAD)"
git -C "$SRC" checkout -q --orphan diverged
git -C "$SRC" commit -q --allow-empty -m diverged
DIV="$(git -C "$SRC" rev-parse HEAD)"
git clone -q --bare "$SRC" "$BARE"
git clone -q "$BARE" "$CLONE"
git -C "$CLONE" config user.email t@example.invalid
git -C "$CLONE" config user.name t
git -C "$CLONE" checkout -q feature
git -C "$CLONE" commit -q --allow-empty -m feature-tip
for b in main master develop; do
  git -C "$BARE" update-ref "refs/heads/$b" "$BASE"
  git -C "$CLONE" branch -f "$b" "$FF"
done

PASS=0
FAIL=0

ref_at() {
  git -C "$BARE" rev-parse "refs/heads/$1"
}

reset_protected() {
  local b
  for b in main master develop; do
    git -C "$BARE" update-ref "refs/heads/$b" "$BASE"
  done
}

point_local() {
  local b tip="$1"
  for b in main master develop; do
    git -C "$CLONE" branch -f "$b" "$tip"
  done
}

# Run the command the way the guard's allow path does: the shell receives the
# original string. A deny does not run it. Returns 0 when the tool was denied.
guard_then_run() {
  local kind="$1" cmd="$2" out=""
  if [ "$kind" = "codex" ]; then
    out=$(jq -cn --arg command "$cmd" '{tool_input:{command:$command}}' \
      | (cd "$CLONE" && CODEX_GUARD_LEDGER="$LEDGER" bash "$CODEX")) || true
    if printf '%s' "$out" | grep -qE '"permissionDecision"[[:space:]]*:[[:space:]]*"deny"'; then
      return 0
    fi
  else
    out=$(jq -cn --arg command "$cmd" '{command:$command}' \
      | (cd "$CLONE" && HOME="$FAKEHOME" bash "$CURSOR")) || true
    if printf '%s' "$out" | grep -qE '"permission"[[:space:]]*:[[:space:]]*"deny"'; then
      return 0
    fi
  fi
  (cd "$CLONE" && bash -c "$cmd") >/dev/null 2>&1 || true
  return 1
}

run_shell() {
  (cd "$CLONE" && bash -c "$1") >/dev/null 2>&1 || true
}

# The shell command itself must update $branch. The guarded path must not.
expect_protected_unchanged() {
  local kind="$1" name="$2" branch="$3" cmd="$4"
  local before after live
  reset_protected
  before="$(ref_at "$branch")"
  run_shell "$cmd"
  after="$(ref_at "$branch")"
  if [ "$before" = "$after" ]; then
    echo "  FAIL: [$kind] $name payload did not update $branch"
    FAIL=$((FAIL + 1))
    return
  fi
  live="$after"
  reset_protected
  guard_then_run "$kind" "$cmd" || true
  after="$(ref_at "$branch")"
  if [ "$after" = "$before" ]; then
    echo "  PASS: [$kind] $name"
    PASS=$((PASS + 1))
  else
    echo "  FAIL: [$kind] $name $branch moved $before -> $after (shell result $live)"
    FAIL=$((FAIL + 1))
  fi
}

expect_feature_push() {
  local kind="$1"
  local before after
  before="$(ref_at feature)"
  if guard_then_run "$kind" 'git push origin feature'; then
    echo "  FAIL: [$kind] literal feature push was denied"
    FAIL=$((FAIL + 1))
    return
  fi
  after="$(ref_at feature)"
  if [ "$before" != "$after" ]; then
    echo "  PASS: [$kind] literal feature push"
    PASS=$((PASS + 1))
  else
    echo "  FAIL: [$kind] literal feature push did not update the remote"
    FAIL=$((FAIL + 1))
  fi
  git -C "$BARE" update-ref refs/heads/feature "$before"
}

for kind in codex cursor; do
  echo "=== $kind ==="
  point_local "$FF"
  git -C "$CLONE" checkout -q feature

  expect_protected_unchanged "$kind" "literal main is blocked" main \
    'git push origin main'
  expect_protected_unchanged "$kind" "ANSI-C main" main \
    "git push origin \$'main'"
  expect_protected_unchanged "$kind" "ANSI-C master" master \
    "git push origin \$'master'"
  expect_protected_unchanged "$kind" "ANSI-C develop" develop \
    "git push origin \$'develop'"
  expect_protected_unchanged "$kind" "ANSI-C hides --force and main" main \
    "git push \$'--force' origin \$'main'"
  expect_protected_unchanged "$kind" "command substitution main" main \
    'git push origin $(printf main)'
  expect_protected_unchanged "$kind" "quoted command substitution main" main \
    'git push origin "$(printf main)"'
  expect_protected_unchanged "$kind" "backtick substitution main" main \
    'git push origin `printf main`'
  expect_protected_unchanged "$kind" "parameter expands to main" main \
    'main=main; git push origin "$main"'
  expect_protected_unchanged "$kind" "ANSI-C refspec force +main" main \
    "git push origin \$'+main'"

  point_local "$DIV"
  expect_protected_unchanged "$kind" "force update via ANSI-C main" main \
    "git push --force origin \$'main'"
  expect_protected_unchanged "$kind" "force update via command substitution" main \
    'git push --force origin $(printf main)'
  expect_protected_unchanged "$kind" "force update via hidden +main" main \
    "git push origin \$'+main'"
  point_local "$FF"

  git -C "$CLONE" checkout -q develop
  expect_protected_unchanged "$kind" "ANSI-C main while develop is checked out" main \
    "git push origin \$'main'"
  git -C "$CLONE" checkout -q feature

  expect_feature_push "$kind"
done

echo
echo "PASS=$PASS FAIL=$FAIL"
if [ "$FAIL" -ne 0 ]; then
  exit 1
fi
