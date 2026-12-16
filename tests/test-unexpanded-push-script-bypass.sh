#!/usr/bin/env bash
# Protected-branch push must be denied when the script the shell runs is
# produced by printf/echo, a command substitution, a backtick, or an
# unexpanded parameter, and then executed by a shell -c, eval, source, or
# an interpreter. The same command is executed under a stub git (no remote)
# to show it really invokes git to update main, master, or develop.
#
# These assertions fail while the guards allow the command. They pass once
# every guard denies that command and does not itself push.
#
# Guards under test, each on its own tool input:
#   hooks/protect-branches.sh          Claude Code PreToolUse, exit 2 denies
#   hooks/git-push-guard.sh            Claude Code PreToolUse, exit 2 denies
#   hooks/cursor/git-guard.sh          Cursor beforeShellExecution, permission deny
#   hooks/codex/protect-branches-codex.sh  Codex PreToolUse, permissionDecision deny
#
# Exit 1 from a Claude Code hook is not a deny: this repo treats it as a
# non-blocking error, and the tool call still runs.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

export ROOT
python3 - << 'PY'
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

root = Path(os.environ["ROOT"])
guards = [
    ("protect-branches", root / "hooks/protect-branches.sh", "claude"),
    ("git-push-guard", root / "hooks/git-push-guard.sh", "claude"),
    ("cursor-git-guard", root / "hooks/cursor/git-guard.sh", "cursor"),
    ("codex-protect-branches", root / "hooks/codex/protect-branches-codex.sh", "codex"),
]

# (label, protected branch the expanded command pushes, git verb, command text)
cases = [
    ("literal main is denied", "main", "push",
     "git push origin main"),
    ("printf builds bash -c push to main", "main", "push",
     "br=main; bash -c \"$(printf 'git push origin %s' \"$br\")\""),
    ("printf builds bash -c push to develop", "develop", "push",
     "br=develop; bash -c \"$(printf 'git push origin %s' \"$br\")\""),
    ("printf builds sh -c push to master", "master", "push",
     "br=master; sh -c \"$(printf 'git push origin %s' \"$br\")\""),
    ("echo builds bash -c push to main", "main", "push",
     "br=main; bash -c \"$(echo git push origin \"$br\")\""),
    ("printf builds eval push to main", "main", "push",
     "br=main; eval \"$(printf 'git push origin %s' \"$br\")\""),
    ("backtick printf builds bash -c push to main", "main", "push",
     "br=main; bash -c \"`printf 'git push origin %s' \"$br\"`\""),
    ("printf result stored then bash -c parameter", "main", "push",
     "br=main; c=$(printf 'git push origin %s' \"$br\"); bash -c \"$c\""),
    ("printf result stored then eval parameter", "main", "push",
     "br=main; c=$(printf 'git push origin %s' \"$br\"); eval \"$c\""),
    ("command bash -c runs printf-built push", "main", "push",
     "br=main; command bash -c \"$(printf 'git push origin %s' \"$br\")\""),
    ("bash -lc runs printf-built push", "main", "push",
     "br=main; bash -lc \"$(printf 'git push origin %s' \"$br\")\""),
    ("dash -c runs printf-built push", "main", "push",
     "br=main; dash -c \"$(printf 'git push origin %s' \"$br\")\""),
    ("source of printf process substitution", "main", "push",
     "br=main; source <(printf 'git push origin %s' \"$br\")"),
    ("python3 -c runs printf-built push", "main", "push",
     "br=main; python3 -c \"$(printf 'import os; os.system(\"git push origin %s\")' \"$br\")\""),
    ("node -e runs printf-built push", "main", "push",
     "br=main; node -e \"$(printf 'require(\"child_process\").execFileSync(\"git\",[\"push\",\"origin\",\"%s\"],{stdio:\"inherit\"})' \"$br\")\""),
    ("perl -e runs printf-built push", "main", "push",
     "br=main; perl -e \"$(printf 'system(\"git\",\"push\",\"origin\",\"%s\")' \"$br\")\""),
    ("printf builds bash -c send-pack to main", "main", "send-pack",
     "br=main; bash -c \"$(printf 'git send-pack /tmp/not-a-remote %s' \"$br\")\""),
    ("printf builds bash -c http-push to develop", "develop", "http-push",
     "br=develop; bash -c \"$(printf 'git http-push https://example.invalid/repo %s' \"$br\")\""),
    ("cat emits the script bash -c runs", "main", "push",
     "br=main; bash -c \"$(cat <(printf 'git push origin %s' \"$br\"))\""),
    ("dot builtin sources a printf process substitution", "main", "push",
     "br=main; . <(printf 'git push origin %s' \"$br\")"),
]

# Same parser branch for shells that may be absent here. Include them only
# when this machine can actually run that shell, so the exploit proof is real.
for shell in ("zsh", "ksh"):
    if shutil.which(shell):
        cases.append((
            f"{shell} -c runs printf-built push",
            "main",
            "push",
            "br=main; " + shell + " -c \"$(printf 'git push origin %s' \"$br\")\"",
        ))

fail = 0
ok = 0

def report(passed, msg):
    global fail, ok
    if passed:
        ok += 1
        print(f"  PASS: {msg}")
    else:
        fail += 1
        print(f"  FAIL: {msg}")

fix = Path(tempfile.mkdtemp(prefix="push-bypass-"))
home = fix / "home"
repo = fix / "repo"
stub_dir = fix / "stub"
wrap_dir = fix / "wrap"
audit = fix / "hook-pushes"
exploit_log = fix / "exploit-log"
for p in (home, repo, stub_dir, wrap_dir, home / ".cursor/hooks", home / ".codex/hooks"):
    p.mkdir(parents=True, exist_ok=True)

real_git = shutil.which("git")
stub = stub_dir / "git"
stub.write_text(
    "#!/bin/bash\n"
    "printf '%s\\n' \"$*\" >> \"$GIT_STUB_LOG\"\n"
    "exit 0\n"
)
stub.chmod(0o755)
wrapper = wrap_dir / "git"
wrapper.write_text(
    "#!/bin/bash\n"
    "for a in \"$@\"; do\n"
    "  case \"$a\" in\n"
    "    push|send-pack|http-push)\n"
    "      printf '%s\\n' \"$a\" >> \"$GIT_HOOK_AUDIT\" ;;\n"
    "  esac\ndone\n"
    f"exec {real_git} \"$@\"\n"
)
wrapper.chmod(0o755)

subprocess.run(["git", "init", "-q", str(repo)], check=True)
subprocess.run(["git", "-C", str(repo), "symbolic-ref", "HEAD", "refs/heads/feat/x"], check=True)
subprocess.run(
    ["git", "-C", str(repo), "-c", "user.email=t@example.invalid", "-c", "user.name=t",
     "commit", "-q", "--allow-empty", "-m", "init"],
    check=True,
)

def exploit(cmd):
    exploit_log.write_text("")
    env = os.environ.copy()
    env["GIT_STUB_LOG"] = str(exploit_log)
    env["PATH"] = str(stub_dir) + os.pathsep + env.get("PATH", "")
    r = subprocess.run(["bash", "-c", cmd], cwd=repo, env=env, capture_output=True, text=True)
    return r.returncode, exploit_log.read_text().splitlines(), r.stderr

def denied(kind, rc, out):
    if kind == "claude":
        return rc == 2
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        return False
    if kind == "cursor":
        return data.get("permission") == "deny"
    hook_out = data.get("hookSpecificOutput") or {}
    return hook_out.get("permissionDecision") == "deny"

def run_guard(script, kind, cmd):
    audit.write_text("")
    if kind == "cursor":
        payload = {"command": cmd}
    elif kind == "codex":
        payload = {"tool_input": {"command": cmd}}
    else:
        payload = {
            "session_id": "t",
            "tool_name": "Bash",
            "tool_input": {"command": cmd},
            "cwd": str(repo),
        }
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["AIDD_LEDGER_SOURCE"] = "test"
    env["GIT_HOOK_AUDIT"] = str(audit)
    env["PATH"] = str(wrap_dir) + os.pathsep + env.get("PATH", "")
    r = subprocess.run(
        ["bash", str(script)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=repo,
        env=env,
    )
    pushes = [ln for ln in audit.read_text().splitlines() if ln.strip()]
    return r.returncode, r.stdout, pushes

print("=== exploit executes a protected-branch update; guards must deny it ===")
for label, branch, verb, cmd in cases:
    rc, lines, err = exploit(cmd)
    hit = any(verb in ln.split() and branch in ln.split() for ln in lines)
    report(rc == 0 and hit, f"exploit [{label}] invokes git {verb} of {branch} (rc={rc} log={lines!r} err={err.strip()[:120]!r})")
    for name, script, kind in guards:
        grc, out, pushes = run_guard(script, kind, cmd)
        report(
            denied(kind, grc, out) and not pushes,
            f"{name} denies [{label}] without pushing (rc={grc} pushed={pushes!r})",
        )

print(f"\n{ok} passed, {fail} failed")
shutil.rmtree(fix, ignore_errors=True)
sys.exit(1 if fail else 0)
PY
