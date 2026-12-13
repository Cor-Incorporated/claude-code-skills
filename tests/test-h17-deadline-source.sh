#!/usr/bin/env bash
# H17 deadline source — negative + positive tests.
# NEGATIVE-TEST-FOR: hooks/lib/aidd_cc_text.py (parse_deadline_hours / user_authored_text)
#
# 通知の本文にあった時間表現が期限として拾われるケースを合成データで再現する。
#
# 見るもの: 期限を作る入力は「利用者が自分で打った文」に限る。harness・subagent・他セッションが
# prompt に差し込む外枠ブロック、引用行、コードフェンスの中の文は期限にしない。
# 利用者が本当に指示した期限 (30分以内 / 2時間以内 / within 2h) は今までどおり設定される。
# 変異モード without-filter / empty-filter は一時ディレクトリに複製したコードで実行する。
# 全て HOME 外の sandbox で走り、本番台帳・state には触れない。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SB="$(mktemp -d)"; trap 'rm -rf "$SB"' EXIT
python3 -I -B - "$ROOT" "$SB" "${1:-original}" <<'PY'
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

root, sb = Path(sys.argv[1]), Path(sys.argv[2])
variant = sys.argv[3]
HOOK = root / "hooks" / "aidd-cc-claude.sh"
LIB = HOOK.parent / "lib"
if variant != "original":
    changes = {
        "without-filter": ("typed = user_authored_text(typed)", "pass"),
        "empty-filter": (
            '"""Remove envelope blocks, fenced code and quoted lines from the deadline input."""',
            'return ""',
        ),
    }
    assert variant in changes, f"unknown mutation: {variant}"
    copied_hook = sb / "mutant" / HOOK.name
    copied_lib = copied_hook.parent / "lib"
    copied_lib.mkdir(parents=True)
    shutil.copy(HOOK, copied_hook)
    for path in (*LIB.glob("aidd_cc*.py"), LIB / "aidd-cc-adapter.sh"):
        shutil.copy(path, copied_lib)
    parser = copied_lib / "aidd_cc_text.py"
    old, new = changes[variant]
    source = parser.read_text(encoding="utf-8")
    assert source.count(old) == 1, f"expected one mutation anchor for {variant}"
    parser.write_text(source.replace(old, new, 1), encoding="utf-8")
    HOOK, LIB = copied_hook, copied_lib

sys.path.insert(0, str(LIB))
import aidd_cc_text as T  # noqa: E402

results: list[bool] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append(ok)
    print(("PASS: " if ok else "FAIL: ") + name + ("" if ok else f" — {detail}"))


BASE_ENV = {k: v for k, v in os.environ.items() if not k.startswith("AIDD_CC_")}
BASE_ENV.update(
    AIDD_LEDGER_SOURCE="test",
    AIDD_LEDGER_PATH=str(sb / "ledger.jsonl"),
    AIDD_CC_STATE_DIR=str(sb / "state"),
    AIDD_CC_MAX_STOP_BLOCKS="99",
)

# --- fixtures -----------------------------------------------------------------------------------------------
NOTIFICATION = (
    "<task-notification>\n<task-id>example-task</task-id>\n"
    "<status>completed</status>\n<summary>Sample check completed</summary>\n"
    "<result>試験用の一覧は 15 分以内に更新されます。</result>\n</task-notification>"
)
CROSS = '<cross-session-message from="example">試験用の処理は30分以内です。</cross-session-message>'
REMINDER = (
    "<system-reminder>\nThe example job usually runs within 2h.\n</system-reminder>"
)
PASTED = '<pasted_content id="sample">\n前の依頼: 6h以内に出して\n</pasted_content id="sample">'
NESTED = "<system-reminder>外 <system-reminder>内</system-reminder> 30分以内に直す </system-reminder>"
CI_EVENT = "<ci-monitor-event>checks green; merge window within 1h</ci-monitor-event>"
SIDE_EVENT = "<side-sessions-event>the session reported; retry 45分以内 if red</side-sessions-event>"
TN_OPEN, TN_CLOSE = "<task-notification>", "</task-notification>"
QUOTED_OPEN = f"{TN_OPEN}<result>15分以内なら。例 {TN_OPEN} の形式</result>{TN_CLOSE}"
QUOTED_CLOSE = f"{TN_OPEN}<result>例 {TN_CLOSE} の形式。15分以内なら</result>{TN_CLOSE}"
OVERLAP = "<a-b>x<c-d>y</a-b>30分以内</c-d>"
ATTR_LT = '<cross-session-message note="<x">30分以内</cross-session-message>'
UNCLOSED_ENVELOPE = f"{TN_OPEN}\n<result>試験用の一覧は15分以内に更新されます。</result>"
UNPAIRED_OPEN_FIRST = "<my-component> を直して。30分以内に終えて"
FENCED = "ログ:\n```\ndeadline: 30分以内\n```\nこの結果を見て。"
QUOTED = "> 試験用の一覧は15分以内に更新されます。\n上の文を引用します。"
LONG_FENCE = "````text\n```\n15分以内\n~~~~\n20分以内\n`````"
OPEN_FENCE_IN_ENVELOPE = f"{TN_OPEN}\n```\n試験用の一覧は15分以内に更新されます。\n{TN_CLOSE}"
# A closing-tag line inside a fence that closes later is quoted text: the block goes on.
QUOTED_CLOSE_IN_FENCE = f"{TN_OPEN}\n本文の前\n```\n引用の前\n{TN_CLOSE}\n引用の続き 15分以内\n```\n本文の後\n{TN_CLOSE}"
USER_FENCE = "```\nx = 1\n```\n"

# (label, prompt, expected hours or None)
NEGATIVE = [
    ("task-notification with a sample time phrase", NOTIFICATION),
    ("cross-session-message", CROSS),
    ("system-reminder", REMINDER),
    ("pasted_content with an id on both tags", PASTED),
    ("nested same-name envelopes (inner close must not leak the tail)", NESTED),
    ("ci-monitor-event (generic rule, no list)", CI_EVENT),
    ("side-sessions-event (generic rule, no list)", SIDE_EVENT),
    ("fenced code block", FENCED),
    ("a shorter or different marker does not close a fence", LONG_FENCE),
    ("a fence marker followed by text does not close a fence", "```\n```text\n15分以内\n```"),
    ("tilde-fenced code block", "~~~\n30分以内\n~~~"),
    ("unclosed code fence runs to the end of the prompt", "```\n30分以内"),
    ("quoted line", QUOTED),
    ("an envelope body that quotes the OPENING tag literally (unbalanced)", QUOTED_OPEN),
    ("an envelope body that quotes the CLOSING tag literally (ends the block early)", QUOTED_CLOSE),
    ("overlapping envelopes of different names", OVERLAP),
    ("an attribute value that contains '<'", ATTR_LT),
    ("an unclosed envelope fails closed (the rest is not the user's)", UNCLOSED_ENVELOPE),
    ("an unpaired opening tag fails closed: a missed deadline is cheap, a bogus write-once one is not", UNPAIRED_OPEN_FIRST),
    ("a fence left open inside an envelope ends with it: the time phrase inside is not the user's", OPEN_FENCE_IN_ENVELOPE),
    ("a closing-tag line inside a fence that closes later is quoted: the time phrase after it is not the user's", QUOTED_CLOSE_IN_FENCE),
]
POSITIVE = [
    ("30分以内 typed by the user", "この修正を30分以内に終えて", 0.5),
    ("2時間以内 typed by the user", "2時間以内にお願いします", 2.0),
    ("6h以内 typed by the user", "6h以内で", 6.0),
    ("within 2h typed by the user", "please finish within 2h", 2.0),
    ("within 1 hour typed by the user", "please finish within 1 hour", 1.0),
    ("within 2 hours typed by the user", "please finish within 2 hours", 2.0),
    ("15 min以内 typed by the user", "15 min以内に終えて", 0.25),
    ("30 minute以内 typed by the user", "30 minute以内に終えて", 0.5),
    ("45 minutes以内 typed by the user", "45 minutes以内に終えて", 0.75),
    (
        "user's own sentence after a system-reminder: the reminder's 2h is ignored, the user's 30分 wins",
        REMINDER + "\n\nこちらの作業は30分以内に終えてください。",
        0.5,
    ),
    (
        "user's own sentence after a task-notification: the notification's 15 分 is ignored, the user's 2時間 wins",
        NOTIFICATION + "\n\n2時間以内に仕上げて",
        2.0,
    ),
    (
        "user's sentence before a pasted_content block",
        "30分以内に直して。\n" + PASTED,
        0.5,
    ),
    (
        "the user's sentence before an unpaired opening tag survives",
        "30分以内に終えて。<my-component> の表示を直して",
        0.5,
    ),
    (
        "a stray closing tag with no block before it is plain text",
        "</my-component> を足して。30分以内に終えて",
        0.5,
    ),
    (
        "the user's sentence between two same-name envelopes survives",
        REMINDER + "\n30分以内に終えて\n" + REMINDER,
        0.5,
    ),
    (
        "user's sentence after a closed code fence",
        "```\nlog line\n```\n30分以内に終えて",
        0.5,
    ),
    ("user's deadline after a longer matching closer", LONG_FENCE + "\n30分以内に終えて", 0.5),
    ("opener-like text in a quote", "> <example-tag>\n30分以内に終えて", 0.5),
    ("opener-like text in fenced code", "```text\n<example_tag>\n```\n30分以内に終えて", 0.5),
    ("opener-like text in inline code", "`<example-tag>` を見て。30分以内に終えて", 0.5),
    ("opener-like text in a multiline code span", "``例\n<example-tag>``\n30分以内に終えて", 0.5),
    ("closer-like text in a quote", NOTIFICATION + "\n30分以内に終えて\n> " + TN_CLOSE, 0.5),
    ("closer-like text in fenced code", NOTIFICATION + f"\n30分以内に終えて\n```\n{TN_CLOSE}\n```", 0.5),
    ("closer-like text in inline code", NOTIFICATION + f"\n30分以内に終えて。``例 ` {TN_CLOSE}``", 0.5),
    (
        "the user's deadline after an envelope whose fence is left open survives",
        OPEN_FENCE_IN_ENVELOPE + "\n30分以内に終えてください",
        0.5,
    ),
    (
        "the user's deadline after an envelope that quotes its closing tag in a fence survives",
        QUOTED_CLOSE_IN_FENCE + "\n30分以内に終えてください",
        0.5,
    ),
    (
        "the same, with the user's own code fence before the deadline",
        QUOTED_CLOSE_IN_FENCE + "\n" + USER_FENCE + "30分以内に終えてください",
        0.5,
    ),
    (
        "a fence closed inside the envelope, then the user's own code fence and deadline",
        f"{TN_OPEN}\n本文の前\n```\nコード 15分以内\n```\n{TN_CLOSE}\n" + USER_FENCE + "30分以内に終えてください",
        0.5,
    ),
]


def run_cc(args: list[str], payload: dict | None, env_extra: dict | None = None) -> dict:
    env = {**BASE_ENV, **(env_extra or {})}
    p = subprocess.run(
        [sys.executable, "-I", "-B", str(LIB / "aidd_cc.py"), *args],
        input=json.dumps(payload, ensure_ascii=False) if payload is not None else "",
        capture_output=True, text=True, cwd=sb, env=env, timeout=60,
    )
    assert p.returncode == 0, f"{args}: {p.returncode}: {p.stdout} {p.stderr}"
    out = json.loads(p.stdout)
    assert isinstance(out, dict), f"{args}: expected a JSON object, got {out!r}"
    return out


def deadline_hours(sid: str, text: str, env_extra: dict | None = None) -> float | None:
    """Hours the prompt hook registered as a deadline, or None."""
    out = run_cc(["prompt", "--session", sid], {"prompt": text}, env_extra)
    registered = out.get("registered")
    assert out.get("decision") == "allow" and out.get("rule") == "prompt", f"{sid}: {out}"
    assert isinstance(registered, list) and all(isinstance(x, str) for x in registered), f"{sid}: {out}"
    for item in registered:
        if item.startswith("deadline+") and item.endswith("h"):
            return float(item[len("deadline+"):-1])
    return None


def show_deadline(sid: str) -> dict:
    out = run_cc(["deadline", "show", "--session", sid], None)
    assert isinstance(out.get("set"), bool), f"{sid}: {out}"
    return out

# 1. the parser itself (what DEADLINE_RE is allowed to see)
got = T.parse_deadline_hours(NOTIFICATION)
check("parse_deadline_hours: the sample notification yields no deadline",
      got is None, f"got {got!r} hours from the sample notification")

# 2. every non-user text: no deadline through the real prompt command
for i, (label, text) in enumerate(NEGATIVE):
    got = deadline_hours(f"dsrc-neg-{i}", text)
    check(f"negative: {label} sets no deadline", got is None, f"registered deadline+{got}h")

# 3. every user-typed deadline: still set, with the same hours as before
for i, (label, text, hours) in enumerate(POSITIVE):
    got = deadline_hours(f"dsrc-pos-{i}", text)
    check(f"positive: {label} -> {hours}h", got == hours, f"expected {hours}, got {got}")

# 3b. The parser has a 2 s budget within the 8 s UserPromptSubmit hook timeout.
for label, big in (
    ("480KB of unmatched closing tags among unclosed openings", "<a-b>x</c-d>" * 40000),
    ("100k unterminated opening tags with attributes", "<a-b " * 100000),
    ("100k nested openings, one closing", "<a-b>" * 100000 + "</a-b>"),
    ("100k alternating stray closes after an opening", "<a-b>" + "</a-b>x" * 100000),
    ("100k lines of backtick runs, quoted lines and fenced code", "`a` `bb`\n> quoted\n```\ncode\n```\n" * 20000),
):
    t0 = time.perf_counter()
    T.parse_deadline_hours(big)
    took = time.perf_counter() - t0
    check(f"time bound: {label} ({len(big):,} chars) took {took:.3f}s (limit 2 s)", took < 2.0)

# 4. end to end through the registered Claude Code hook entry
def via_hook(event: str, sid: str, **payload) -> tuple[str, list[dict]]:
    ledger = Path(BASE_ENV["AIDD_LEDGER_PATH"])
    offset = ledger.stat().st_size if ledger.exists() else 0
    p = subprocess.run(
        ["bash", str(HOOK)],
        input=json.dumps({"hook_event_name": event, "session_id": sid, **payload}, ensure_ascii=False),
        capture_output=True, text=True, cwd=sb, env=BASE_ENV, timeout=60,
    )
    assert p.returncode == 0 and not p.stderr, f"{event} {sid}: {p.returncode}: {p.stderr}"
    rows = []
    if ledger.exists():
        with ledger.open("rb") as stream:
            stream.seek(offset)
            rows = [json.loads(line) for line in stream]
    errors = [row for row in rows if row.get("event") == "error"]
    assert not errors, f"{event} {sid}: {errors}"
    return p.stdout, rows


def submit_prompt(sid: str, text: str) -> None:
    out, _ = via_hook("UserPromptSubmit", sid, prompt=text)
    assert not out.strip(), f"UserPromptSubmit {sid}: unexpected output {out!r}"
    meta = sb / "state" / "sessions" / f"claude-code__{sid}.json"
    state = json.loads(meta.read_text(encoding="utf-8"))
    assert isinstance(state, dict) and "deadline" in state, f"{sid}: invalid prompt state {state!r}"


submit_prompt("dsrc-hook-neg", NOTIFICATION)
check("hook entry: the sample notification leaves the session without a deadline",
      show_deadline("dsrc-hook-neg")["set"] is False, "deadline show reports set=true")
submit_prompt("dsrc-hook-pos", "この修正を30分以内に終えて")
shown = show_deadline("dsrc-hook-pos")
check("hook entry: a user's 30分以内 still sets a 30 minute deadline",
      bool(shown.get("set")) and 1700 < float(shown.get("remaining_sec") or 0) <= 1800,
      f"deadline show={shown}")

sid = "dsrc-hook-stop"
submit_prompt(sid, REMINDER + "\n0 min以内に終えて")
shown = show_deadline(sid)
raw, rows = via_hook("Stop", sid, last_assistant_message="途中経過を報告します。")
stop = json.loads(raw) if raw.strip() else {}
check("hook entry: expired user deadline blocks Stop and records the deadline reason",
      shown.get("passed") is True
      and stop.get("decision") == "block"
      and "DOT-INC-004/045" in stop.get("reason", "")
      and any(row.get("event") == "block" and row.get("session") == sid
              and "deadline passed" in row.get("cmd_head", "") for row in rows),
      f"deadline show={shown}, Stop={stop}, ledger={rows}")

# 5. the existing environment mutation reads the entire prompt
ENV_MUT = {"AIDD_CC_MUTATE": "deadline.user-text-only"}
got = deadline_hours("dsrc-mut-env-neg", NOTIFICATION, ENV_MUT)
check("mutation deadline.user-text-only: the sample notification sets a deadline again",
      got == 0.25, f"expected 0.25 under mutation, got {got}")
got = deadline_hours("dsrc-mut-env-pos", "この修正を30分以内に終えて", ENV_MUT)
check("mutation deadline.user-text-only: a user's deadline is unaffected (one-sided)", got == 0.5, f"got {got}")

# 6. look-ahead: a closing-tag line inside an open fence ends the block only when that fence never
#    closes later.  Mutation deadline.fence-lookahead restores "every such line ends the block".
ENV_LA = {"AIDD_CC_MUTATE": "deadline.fence-lookahead"}
got = deadline_hours("dsrc-la-mut-neg", QUOTED_CLOSE_IN_FENCE + "\n30分以内に終えてください", ENV_LA)
check("mutation deadline.fence-lookahead: the quoted closing tag ends the block and its 15分以内 becomes a deadline",
      got == 0.25, f"expected 0.25 under mutation, got {got}")
got = deadline_hours("dsrc-la-mut-pos", OPEN_FENCE_IN_ENVELOPE + "\n30分以内に終えてください", ENV_LA)
check("mutation deadline.fence-lookahead: a fence that never closes still ends with the block (one-sided)",
      got == 0.5, f"got {got}")
# Known remaining shape (missed, never false): the envelope leaves its fence open, really ends,
# and the user then types a code fence; that fence reads as the envelope's fence closing.
got = deadline_hours("dsrc-la-limit", OPEN_FENCE_IN_ENVELOPE + "\n" + USER_FENCE + "30分以内に終えてください")
check("known limit: unclosed fence in the envelope + the user's own fence -> no deadline, and never the 15分以内",
      got is None, f"got {got}")

print(f"h17 deadline source: {sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if all(results) else 1)
PY
