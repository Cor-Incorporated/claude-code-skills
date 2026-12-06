#!/usr/bin/env bash
# H17 C-ITER key for Codex apply_patch sent as `command`.
#
# Codex sends the patch text of apply_patch either in `patch` or in `command`.
# hooks/lib/aidd_cc.py filled `content` and `file_path` only from `patch`, so every
# patch sent as `command` got the same key (`edit::<hash of empty strings>`, family
# `edit:?`) and the 4th unrelated patch of a session was blocked as "the same edit".
#
# Checks:
#   (a) two patches sent as `command`, with different files and contents, get
#       different keys and families;
#   (b) the same patch sent four times is still blocked on the 4th (the gate lives);
#   (c) the key of a command that is not a patch is unchanged by the adapter;
#   (d) a patch sent as `patch` keeps its key;
#   (e) a patch touching several files: the family names the first file and the key
#       hashes the whole patch text.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LIB="$ROOT/hooks/lib"

python3 -I - "$LIB" <<'PY'
import sys

sys.path.insert(0, sys.argv[1])
import aidd_cc  # noqa: E402
import aidd_cc_controls as c  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("PASS: " + name)
    else:
        failed += 1
        print("FAIL: " + name)
        if detail:
            print("    " + detail)


def key_of(payload):
    tool = aidd_cc._tool_name(payload, "?")
    ti = aidd_cc._tool_input(payload)
    return tool, ti, c.family(tool, ti), c._norm_key(tool, ti)


def patch(path, old, new):
    return "*** Begin Patch\n*** Update File: %s\n@@\n-%s\n+%s\n*** End Patch" % (path, old, new)


# (a) two different patches sent as `command`
pa = {"tool_name": "apply_patch", "tool_input": {"command": patch("a.py", "x", "y")}}
pb = {"tool_name": "apply_patch", "tool_input": {"command": patch("b.md", "p", "q")}}
_, _, fa, ka = key_of(pa)
_, _, fb, kb = key_of(pb)
check("(a) different patches sent as command get different keys", ka != kb, "a=%s b=%s" % (ka, kb))
check("(a) the family names the patched file", (fa, fb) == ("edit:a.py", "edit:b.md"), "a=%s b=%s" % (fa, fb))

# (b) the same patch four times: the 4th is still blocked
tool, ti, _, k = key_of(pa)
rows = [{"event": "pre", "key": k, "ts": float(i)} for i in range(3)]
verdict = c.iteration_check(rows, {"session": "t", "agent": "codex", "notes": []}, tool, ti)
check(
    "(b) the same patch on its 4th occurrence is still blocked",
    verdict.get("decision") == "block"
    and verdict.get("rule") == "iter.repeat-without-delta"
    and verdict.get("streak") == 4,
    str(verdict),
)
rows_two = [{"event": "pre", "key": k, "ts": float(i)} for i in range(2)]
verdict = c.iteration_check(rows_two, {"session": "t", "agent": "codex", "notes": []}, tool, ti)
check("(b) the same patch on its 3rd occurrence is allowed", verdict.get("decision") == "allow", str(verdict))
rows_other = [{"event": "pre", "key": kb, "ts": float(i)} for i in range(3)]
verdict = c.iteration_check(rows_other, {"session": "t", "agent": "codex", "notes": []}, tool, ti)
check("(b) three earlier different patches do not block this one", verdict.get("decision") == "allow", str(verdict))

# (c) a command that is not a patch keeps the key it had before the adapter
for cmd in ("git status", "ls -la", "echo '*** Begin Patch'", "  printf x", "*** Begin Patch\n*** Update File: a.py\n*** End Patch"):
    raw = {"command": cmd}
    payload = {"tool_name": "Bash", "tool_input": dict(raw)}
    tool, ti, fam, key = key_of(payload)
    check(
        "(c) a non-patch command keeps its key: " + cmd,
        "patch" not in ti and "content" not in ti and key == c._norm_key(tool, raw) and fam == c.family(tool, raw),
        "ti=%r key=%s" % (ti, key),
    )

# (d) a patch sent as `patch` keeps its key
pd = {"tool_name": "apply_patch", "tool_input": {"patch": patch("a.py", "x", "y")}}
_, _, fd, kd = key_of(pd)
check(
    "(d) a patch sent as patch keeps its family and a key of that file",
    fd == "edit:a.py" and kd.startswith("edit:a.py:") and kd == ka,
    "patch=%s/%s command=%s/%s" % (fd, kd, fa, ka),
)

# (e) several files: the family names the first file, the key hashes the whole text
two = "*** Begin Patch\n*** Update File: first.py\n@@\n-1\n+2\n*** Add File: second.py\n+x\n*** End Patch"
two_b = two.replace("+x", "+y")
_, _, fe, ke = key_of({"tool_name": "apply_patch", "tool_input": {"command": two}})
_, _, _, ke_b = key_of({"tool_name": "apply_patch", "tool_input": {"command": two_b}})
check("(e) a multi-file patch: the family names the first file", fe == "edit:first.py", fe)
check("(e) a multi-file patch: a change in a later file changes the key", ke != ke_b, "%s %s" % (ke, ke_b))

print("--- %d passed, %d failed ---" % (passed, failed))
sys.exit(1 if failed else 0)
PY
