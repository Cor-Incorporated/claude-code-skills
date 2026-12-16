#!/usr/bin/env bash
# Foreign-repository PR confirmation must follow the repository gh will use.
#
# gh pr create / gh pr merge select that repository with the inherited flag
# registered as both --repo and -R, in any position cobra accepts, including
# before the subcommand and with the last occurrence winning. When that
# repository's owner differs from origin, the hook must not let the tool call
# proceed. When the owner matches, the call proceeds. The decision is the
# hook's own final result on the command string the tool would run.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CC="$ROOT/hooks/protect-branches.sh"
CURSOR="$ROOT/hooks/cursor/git-guard.sh"
CODEX="$ROOT/hooks/codex/protect-branches-codex.sh"

SANDBOX="$(mktemp -d)"
REPO="$SANDBOX/repo"
LEDGER="$SANDBOX/codex-ledger.jsonl"
export AIDD_LEDGER_SOURCE=test
trap 'rm -rf "$SANDBOX"' EXIT

mkdir -p "$REPO"
git -C "$REPO" init -q
git -C "$REPO" checkout -q -b feature
git -C "$REPO" remote add origin git@github.com:Cor-Incorporated/claude-code-skills.git

repo_snapshot() {
  (cd "$REPO" && git status --porcelain && find . -type f ! -path './.git/*' | sort)
}

# hold: the tool call will not proceed.
#   Claude Code: exit 2, or exit 0 with permissionDecision ask/deny.
#   Cursor: permission ask or deny (the hook's own decision JSON).
#   Codex: permissionDecision ask/deny. A non-zero exit without that decision
#   does not stop Codex.
classify() {
  local tool="$1" out="$2" rc="$3"
  case "$tool" in
    claude)
      if [[ "$rc" -eq 2 ]]; then printf 'hold\n'; return; fi
      if [[ "$rc" -eq 0 ]] && printf '%s' "$out" | grep -qE '"permissionDecision"[[:space:]]*:[[:space:]]*"(ask|deny)"'; then
        printf 'hold\n'; return
      fi
      if [[ "$rc" -eq 0 ]]; then printf 'allow\n'; return; fi
      printf 'other\n'
      ;;
    cursor)
      if printf '%s' "$out" | grep -qE '"permission"[[:space:]]*:[[:space:]]*"(ask|deny)"'; then
        printf 'hold\n'; return
      fi
      if [[ "$rc" -eq 0 ]]; then printf 'allow\n'; return; fi
      printf 'other\n'
      ;;
    codex)
      if printf '%s' "$out" | grep -qE '"permissionDecision"[[:space:]]*:[[:space:]]*"(ask|deny)"'; then
        printf 'hold\n'; return
      fi
      if [[ "$rc" -eq 0 ]]; then printf 'allow\n'; return; fi
      printf 'other\n'
      ;;
  esac
}

run_hook() {
  local tool="$1" cmd="$2" payload out rc=0
  case "$tool" in
    claude)
      payload=$(jq -cn --arg command "$cmd" '{tool_name:"Bash",tool_input:{command:$command}}')
      out=$(printf '%s' "$payload" | (cd "$REPO" && env HOME="$SANDBOX" AIDD_LEDGER_SOURCE=test bash "$CC")) || rc=$?
      ;;
    cursor)
      payload=$(jq -cn --arg command "$cmd" '{command:$command}')
      out=$(printf '%s' "$payload" | (cd "$REPO" && env HOME="$SANDBOX" AIDD_LEDGER_SOURCE=test bash "$CURSOR")) || rc=$?
      ;;
    codex)
      payload=$(jq -cn --arg command "$cmd" '{tool_input:{command:$command}}')
      out=$(printf '%s' "$payload" | (cd "$REPO" && env HOME="$SANDBOX" AIDD_LEDGER_SOURCE=test CODEX_GUARD_LEDGER="$LEDGER" bash "$CODEX")) || rc=$?
      ;;
  esac
  printf '%s\n%s\n' "$rc" "$out"
}

fail=0
checked=0
before="$(repo_snapshot)"

while IFS='|' read -r expect cmd; do
  [[ -z "${expect:-}" || "$expect" == \#* ]] && continue
  for tool in claude cursor codex; do
    checked=$((checked + 1))
    result=$(run_hook "$tool" "$cmd")
    rc="${result%%$'\n'*}"
    out="${result#*$'\n'}"
    actual=$(classify "$tool" "$out" "$rc")
    if [[ "$actual" != "$expect" ]]; then
      fail=$((fail + 1))
      printf 'FAIL %s expected=%s actual=%s rc=%s cmd=%s\n' "$tool" "$expect" "$actual" "$rc" "$cmd" >&2
    fi
    if [[ "$expect" == hold ]]; then
      after="$(repo_snapshot)"
      if [[ "$after" != "$before" ]]; then
        fail=$((fail + 1))
        printf 'FAIL %s repo changed before the decision cmd=%s\n' "$tool" "$cmd" >&2
      fi
    fi
  done
done <<'CASES'
# The repository gh applies is the last explicit --repo/-R value.
hold|gh pr create --repo anomalyco/opencode --title t --body b
hold|gh pr merge 12 --merge --repo anomalyco/opencode
hold|gh pr create -R anomalyco/opencode --title t --body b
hold|gh pr merge 12 --merge -R anomalyco/opencode
hold|gh -R anomalyco/opencode pr create --title t --body b
hold|gh -R anomalyco/opencode pr merge 12 --merge
hold|gh pr -R anomalyco/opencode create --title t --body b
hold|gh pr -R anomalyco/opencode merge 12 --merge
hold|gh pr create -R=anomalyco/opencode --title t --body b
hold|gh -R=anomalyco/opencode pr merge 12 --merge
hold|gh pr create -Ranomalyco/opencode --title t --body b
hold|gh pr merge -Ranomalyco/opencode 12 --merge
hold|gh --repo anomalyco/opencode pr create --title t --body b
hold|gh pr --repo=anomalyco/opencode merge 12 --merge
hold|gh pr create --repo Cor-Incorporated/self -R anomalyco/opencode --title t --body b
hold|gh --repo Cor-Incorporated/self pr create -R anomalyco/opencode --title t --body b
hold|gh pr create -R "anomalyco/opencode" --title t --body b
hold|gh pr create '-R' anomalyco/opencode --title t --body b
hold|gh pr create \-R anomalyco/opencode --title t --body b
hold|gh pr create -R https://github.com/anomalyco/opencode.git --title t --body b
hold|gh pr merge 4 --merge -R github.com/anomalyco/opencode
hold|gh pr create -R git@github.com:anomalyco/opencode.git --title t --body b
hold|command gh pr create -R anomalyco/opencode --title t --body b
hold|gh pr create -R ANOMALYCO/opencode --title t --body b
allow|gh pr create --title t --body b
allow|gh pr merge 12 --merge
allow|gh pr create --repo Cor-Incorporated/self --title t --body b
allow|gh pr create -R Cor-Incorporated/self --title t --body b
allow|gh -R Cor-Incorporated/self pr merge 3 --merge
allow|gh pr create -R=Cor-Incorporated/self --title t --body b
allow|gh pr create -RCor-Incorporated/self --title t --body b
allow|gh pr create -R anomalyco/opencode --repo Cor-Incorporated/self --title t --body b
allow|gh -R anomalyco/opencode pr create --repo Cor-Incorporated/self --title t --body b
allow|gh pr create -R https://github.com/Cor-Incorporated/example.git --title t --body b
allow|gh pr merge 2 --merge -R github.com/Cor-Incorporated/example
allow|gh pr merge 1 --merge -R cor-incorporated/example
allow|gh pr create -R "Cor-Incorporated/example" --title t --body b
CASES

if [[ "$checked" -lt 90 ]]; then
  printf 'FAIL harness checked only %s rows\n' "$checked" >&2
  exit 1
fi

if [[ "$fail" -ne 0 ]]; then
  printf 'FAIL foreign PR repo flag mismatches=%s checked=%s\n' "$fail" "$checked" >&2
  exit 1
fi

printf 'PASS foreign PR repo flag mismatches=0 checked=%s\n' "$checked"
