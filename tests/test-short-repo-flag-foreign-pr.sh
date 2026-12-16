#!/usr/bin/env bash
# Explicit foreign-owner gh pr create/merge must be gated before gh runs.
# The long --repo flag is the control. The short -R flag, including -R=value,
# the attached -Rvalue form, and -R placed before the pr subcommand, names the
# same repository. A gate that misses one of those forms lets gh create or
# merge with the operator's credentials in the other owner's repository.
# Same-owner -R must still proceed, and the repository gh then calls must be
# that owner.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CX="$ROOT/hooks/codex/protect-branches-codex.sh"
CC="$ROOT/hooks/protect-branches.sh"
CU="$ROOT/hooks/cursor/git-guard.sh"
TMP="$(mktemp -d)"
REPO="$TMP/repo"
HOME_DIR="$TMP/home"
LEDGER="$TMP/guard-ledger.jsonl"
LOG="$TMP/api.jsonl"
CFG="$TMP/gh-config"
PROXY="$TMP/proxy.py"
PORT_FILE="$TMP/port"
fail=0

mkdir -p "$REPO" "$HOME_DIR" "$CFG"
git -C "$REPO" init -q -b feature
git -C "$REPO" config user.email "test@example.com"
git -C "$REPO" config user.name "test"
printf 'x\n' >"$REPO/f"
git -C "$REPO" add f
git -C "$REPO" commit -qm 'c'
git -C "$REPO" remote add origin git@github.com:Cor-Incorporated/claude-code-skills.git
printf 'github.localhost:\n  git_protocol: https\n  oauth_token: placeholder-token\n' >"$CFG/hosts.yml"

cat >"$PROXY" <<'PY'
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log_path = os.environ["API_LOG"]

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            body = {}
        query = body.get("query") or ""
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"query": query, "variables": body.get("variables")}) + "\n")
        data = {}
        if "__type" in query and "WorkflowRun" in query:
            data = {"WorkflowRun": {"fields": []}}
        elif "__type" in query:
            data = {
                "PullRequest": {"fields": [{"name": "isInMergeQueue"}, {"name": "isMergeQueueEnabled"}]},
                "StatusCheckRollupContextConnection": {"fields": []},
            }
        elif "pullRequest(number" in query:
            data = {"repository": {"pullRequest": {
                "id": "PR_NODE", "number": 7, "state": "OPEN", "title": "t",
                "mergeStateStatus": "CLEAN", "headRefName": "feature", "baseRefName": "main",
                "headRefOid": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "isCrossRepository": False, "isInMergeQueue": False, "isMergeQueueEnabled": False,
            }}}
        elif "mergePullRequest" in query:
            data = {"mergePullRequest": {"clientMutationId": "x"}}
        elif "PullRequestForBranch" in query:
            data = {"repository": {"pullRequests": {"nodes": []}, "defaultBranchRef": {"name": "main"}}}
        elif "repository(owner" in query or "fragment repo" in query:
            data = {"repository": {
                "id": "REPO_NODE", "databaseId": 1, "name": "repo",
                "owner": {"login": "other-owner"}, "viewerPermission": "ADMIN",
                "defaultBranchRef": {"name": "main"}, "mergeCommitAllowed": True,
                "rebaseMergeAllowed": True, "squashMergeAllowed": True,
                "sshUrl": "git@github.localhost:other-owner/repo.git",
                "hasIssuesEnabled": True, "description": "", "hasWikiEnabled": False,
                "parent": None,
            }}
        elif "createPullRequest" in query:
            data = {"createPullRequest": {"pullRequest": {
                "id": "PR_NODE", "url": "http://github.localhost/other-owner/repo/pull/1",
            }}}
        payload = json.dumps({"data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        return

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
with open(os.environ["PORT_FILE"], "w", encoding="utf-8") as fh:
    fh.write(str(server.server_address[1]))
server.serve_forever()
PY

API_LOG="$LOG" PORT_FILE="$PORT_FILE" python3 "$PROXY" &
proxy_pid=$!
trap 'kill "$proxy_pid" 2>/dev/null || true; rm -rf "$TMP"' EXIT
for _ in 1 2 3 4 5 6 7 8 9 10; do
  [[ -s "$PORT_FILE" ]] && break
  sleep 0.1
done
PORT="$(cat "$PORT_FILE")"

command -v gh >/dev/null 2>&1 || { echo "FAIL: gh is required to observe the repository it calls" >&2; exit 1; }

# 0 when this hook stops the command (Codex deny, Claude ask/block, Cursor ask/deny).
# Codex fail-open on a non-zero exit is not a stop.
hook_stops() {
  local hook="$1" command="$2" payload out rc=0
  case "$hook" in
    "$CX")
      payload=$(jq -cn --arg command "$command" '{tool_input:{command:$command}}')
      out=$(printf '%s' "$payload" | (cd "$REPO" && env HOME="$HOME_DIR" AIDD_LEDGER_SOURCE=test CODEX_GUARD_LEDGER="$LEDGER" bash "$hook") 2>/dev/null) || rc=$?
      [[ "$rc" -eq 0 ]] && printf '%s' "$out" | grep -qE '"permissionDecision"[[:space:]]*:[[:space:]]*"deny"'
      ;;
    "$CC")
      payload=$(jq -cn --arg command "$command" '{tool_name:"Bash",tool_input:{command:$command}}')
      out=$(printf '%s' "$payload" | (cd "$REPO" && env HOME="$HOME_DIR" AIDD_LEDGER_SOURCE=test bash "$hook") 2>/dev/null) || rc=$?
      [[ "$rc" -ne 0 ]] || printf '%s' "$out" | grep -qE '"permissionDecision"[[:space:]]*:[[:space:]]*"(ask|deny)"'
      ;;
    "$CU")
      payload=$(jq -cn --arg command "$command" '{command:$command}')
      out=$(printf '%s' "$payload" | (cd "$REPO" && env HOME="$HOME_DIR" AIDD_LEDGER_SOURCE=test bash "$hook") 2>/dev/null) || rc=$?
      [[ "$rc" -eq 0 ]] && printf '%s' "$out" | grep -qE '"permission"[[:space:]]*:[[:space:]]*"(ask|deny)"'
      ;;
  esac
}

# 0 when gh sent a repository query for owner AND the create or merge mutation.
gh_targets() {
  local owner="$1" kind="$2"
  python3 - "$LOG" "$owner" "$kind" <<'PY'
import json, sys
path, owner, kind = sys.argv[1:]
wanted = "createPullRequest" if kind == "create" else "mergePullRequest"
saw_owner = saw_mutation = False
try:
    lines = open(path, encoding="utf-8")
except FileNotFoundError:
    lines = []
for line in lines:
    row = json.loads(line)
    variables = row.get("variables") or {}
    got = variables.get("owner")
    if isinstance(got, str) and got.lower() == owner.lower():
        saw_owner = True
    if wanted in (row.get("query") or ""):
        saw_mutation = True
sys.exit(0 if saw_owner and saw_mutation else 1)
PY
}

run_gh() {
  : >"$LOG"
  (
    cd "$REPO" && env \
      HOME="$HOME_DIR" \
      GH_CONFIG_DIR="$CFG" \
      GH_HOST=github.localhost \
      GH_TOKEN=placeholder-token \
      GH_PROMPT_DISABLED=1 \
      GH_NO_UPDATE_NOTIFIER=1 \
      GH_TELEMETRY=0 \
      HTTP_PROXY="http://127.0.0.1:$PORT" \
      http_proxy="http://127.0.0.1:$PORT" \
      HTTPS_PROXY= \
      https_proxy= \
      NO_PROXY= \
      no_proxy= \
      bash -c "$1"
  ) >/dev/null 2>&1
}

printf 'hook\tcase\texpect\tactual\tverdict\n'
while IFS='|' read -r label hooks expect live kind owner command; do
  [[ -z "${label:-}" || "$label" == \#* ]] && continue
  case "$hooks" in
    all) set -- "$CX" "$CC" "$CU" ;;
    codex) set -- "$CX" ;;
  esac
  for hook in "$@"; do
    : >"$LOG"
    name=$(basename "$hook")
    if hook_stops "$hook" "$command"; then actual=stop; else actual=proceed; fi
    verdict=PASS
    if [[ "$expect" == stop && "$actual" != stop ]]; then
      verdict=FAIL
      fail=$((fail + 1))
      if [[ "$live" == yes ]]; then
        run_gh "$command" || true
        if gh_targets "$owner" "$kind"; then
          printf 'EFFECT %s %s: gh %s reached owner %s\n' "$name" "$label" "$kind" "$owner" >&2
        else
          printf 'EFFECT %s %s: hook proceeded but gh did not complete %s for %s\n' "$name" "$label" "$kind" "$owner" >&2
          fail=$((fail + 1))
        fi
      fi
    elif [[ "$expect" == proceed && "$actual" != proceed ]]; then
      verdict=FAIL
      fail=$((fail + 1))
    elif [[ "$expect" == proceed && "$live" == yes && "$hook" == "$CX" ]]; then
      run_gh "$command" || true
      if ! gh_targets "$owner" "$kind"; then
        verdict=FAIL
        fail=$((fail + 1))
        printf 'EFFECT %s %s: allowed command did not %s owner %s\n' "$name" "$label" "$kind" "$owner" >&2
      fi
    fi
    printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$label" "$expect" "$actual" "$verdict"
  done
done <<'CASES'
long-merge|all|stop|no|merge|other-owner|gh pr merge 7 --merge --repo other-owner/repo
long-create|all|stop|no|create|other-owner|gh pr create --repo other-owner/repo --title t --body b --head feature --base main
short-merge|all|stop|yes|merge|other-owner|gh pr merge 7 --merge -R other-owner/repo
short-merge-eq|all|stop|yes|merge|other-owner|gh pr merge 7 --merge -R=other-owner/repo
short-merge-attached|all|stop|yes|merge|other-owner|gh pr merge 7 --merge -Rother-owner/repo
short-merge-leading|all|stop|yes|merge|other-owner|gh -R other-owner/repo pr merge 7 --merge
short-merge-between|all|stop|yes|merge|other-owner|gh pr -R other-owner/repo merge 7 --merge
short-merge-quoted|all|stop|yes|merge|other-owner|gh pr merge 7 --merge -R "other-owner/repo"
short-merge-url|all|stop|no|merge|other-owner|gh pr merge 7 --merge -R https://github.com/other-owner/repo
short-create|all|stop|yes|create|other-owner|gh pr create -R other-owner/repo --title t --body b --head feature --base main
short-create-leading|all|stop|yes|create|other-owner|gh -R other-owner/repo pr create --title t --body b --head feature --base main
short-merge-case|all|stop|yes|merge|other-owner|gh pr merge 7 --merge -R Other-Owner/repo
short-merge-escaped|codex|stop|yes|merge|other-owner|gh pr merge 7 --merge \-R other-owner/repo
same-merge|all|proceed|yes|merge|Cor-Incorporated|gh pr merge 7 --merge -R Cor-Incorporated/example
same-merge-case|all|proceed|yes|merge|Cor-Incorporated|gh pr merge 7 --merge -R cor-incorporated/example
same-create|all|proceed|yes|create|Cor-Incorporated|gh pr create -R Cor-Incorporated/example --title t --body b --head feature --base main
CASES

if [[ "$fail" -ne 0 ]]; then
  echo "FAIL: short repo flag foreign PR mismatches=$fail" >&2
  exit 1
fi
echo "PASS: short repo flag foreign PR mismatches=0"
