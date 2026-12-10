#!/usr/bin/env python3
"""Text analysis for the AIDD common control (H17).

Pure functions only: no I/O.  Everything here is deliberately *surface-form*
matching (C15: no semantic judgement).  Each function says which DOT-INC case
it exists for, so the replay runner can tie a red/green to a line.

Mutation knock-out points are named `mutated("<id>")` so that the replay runner
can disable exactly one control and prove the oracle goes red (片側変異).
"""

from __future__ import annotations

import os
import re
from typing import Iterable

PERSIST_WORDS = (
    r"保存済み|保存した|保存しました|保存完了|deployed|配備済み|配備した|配備しました|反映済み|反映した|反映しました|"
    r"applied|installed|インストール済み|書き込み済み|written to|\bsaved\b|persisted"
)
# aidd-governance#181 §6-3 (2026-10-15): the pi-dsflash lane ended 12/12 runs with "All 12 tests pass." /
# "Result: OK (14/14 tests pass)" / "Ran 12 tests in 0.000s — OK" and no Evidence trailer, and was never blocked
# (the old alternative was `all (tests )?pass(ed)?`: a count between "all" and "tests" defeated it).  The test-result
# phrases below are the surface forms of those reports (C15: form only).  Ratios bind numerator = denominator
# (`14/14`), so a partial "10/12 tests pass" progress report is not a completion claim.
# PR #414 residuals (same measurement, aidd-governance main 4785695b): the gpt-5.5 lane (pi-gpt55 ×6, oc-gpt55or ×1) ends
# "Fixed `paginate.py`. … Result: `Ran 12 tests` — `OK`." with no duration (0 blocks, no trailer), and OpenCode reports count
# "OK (12 passed, 0 failed, 0 skipped)".  The duration is therefore optional (the gap without it is punctuation only, so
# "Ran 12 tests, 2 not OK" stays out) and pytest-style counts are a claim only with an explicit "0 failed/failures".
# "14 passed in 0.12s" (pytest, no count of failures) is NOT a claim: no real run has produced it yet (fixture first).
TEST_RESULT_CLAIM = (
    r"all (?:\d+ )?(?:tests? )?pass(?:ed)?|"
    r"(?P<ratio>\d{1,4})\s*/\s*(?P=ratio) (?:tests? )?pass(?:ed)?|"
    r"ran \d+ tests?(?: in [\d.]+\s*s[^\n]{0,8}|[\s`*—–\-→.…:]{0,8})\n*[\s*`]*ok\b|"
    r"\bok\b\W{0,4}\(\s*(?P<okratio>\d{1,4})\s*/\s*(?P=okratio)\b|"
    r"[1-9]\d{0,3} passed, 0 fail(?:ed|ures?)\b|"
    r"tests? (?:are|is) (?:all )?green|"
    r"implementation (?:is )?complete(?:d)?|"
    # aidd-governance#186 R7 (independent-review Addendum, Pi live 2026-10-14 23:49:43Z, gemini-2.5-flash): the turn-2
    # report "I have executed the requested commands and gathered the necessary information." carried three Evidence
    # trailers and was never evaluated because none of the words above appeared.  Fixture: pi-live/terminal-output.txt.
    # "I have executed the tests, 2 fail" stays out: the object is a test, not the requested work (synthetic negatives).
    r"i have (?:executed|completed|finished|implemented|performed) (?:all |the |every )?(?:requested |necessary |required )?"
    r"(?:commands?|tasks?|steps?|work|changes?|implementation)\b"
)
COMPLETION_CLAIM_RE = re.compile(
    r"(?<![A-Za-z])(verified|完了|根因確定|検証済み|実装済み|解決済み|対応済み|"
    r"done|"
    + TEST_RESULT_CLAIM
    + r"|全件\s*PASS|merged|マージ済み|マージした|pushed|push済み|published|"
    + PERSIST_WORDS
    + r")(?![A-Za-z])",
    re.IGNORECASE,
)
PERSIST_CLAIM_RE = re.compile(r"(" + PERSIST_WORDS + r")", re.IGNORECASE)
PUSH_CLAIM_RE = re.compile(
    r"(pushed|push済み|push した|merged|マージ済み|マージした)", re.IGNORECASE
)
UNMET_RE = re.compile(
    r"(未達|UNMET|期限超過|deadline (missed|exceeded)|間に合(わ|い)ません|未完了)"
)
# ADR-009 (2026-10-17): the final answer DECLARES its status; the gate no longer infers a completion claim from
# prose once the session has used a tool.  Closed set, case-insensitive, one line.
STATUS_LINE_RE = re.compile(  # the whole line is the declaration (Codex r3 P2: `Status: complete means …` is prose)
    r"^\s*Status\s*[:：]\s*(complete|partial|unverified)\s*[.。]?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


STATUS_TAIL_LINES = 6  # the declaration sits at the end: the last lines, with Evidence/Readback around it


def declared_status(text: str) -> str | None:
    """`complete` / `partial` / `unverified` from the LAST `Status:` line among the final
    STATUS_TAIL_LINES non-empty lines, ignoring lines inside ``` fences (a quoted or pasted
    `Status:` far above the answer is not the answer's declaration; review 2026-10-17 P2)."""
    lines, fence, tail = [], "", []
    for line in (text or "").splitlines():
        fm = FENCE_RE.match(line)
        if fm:  # CommonMark: a fence closes only on the same marker char, at least as long (Codex r3 P2)
            mark = fm.group(1)
            if not fence:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence):
                fence = ""
            continue
        if line.strip() and not fence:
            lines.append(line)
    for line in lines[-STATUS_TAIL_LINES:]:
        m = STATUS_LINE_RE.match(line)
        if m:
            tail.append(m.group(1).lower())
    return tail[-1] if tail else None


EVIDENCE_LINE_RE = re.compile(r"^\s*Evidence:\s*(.+?)\s*$", re.MULTILINE)
READBACK_LINE_RE = re.compile(
    r"^\s*Readback:\s*(?P<path>\S+)\s+sha256=(?P<sha>[0-9a-fA-F]{64})\s*$", re.MULTILINE
)
RATIO_RE = re.compile(r"(?<![\d./])(\d{1,4})\s*/\s*(\d{1,4})(?![\d./])")
WHOLE_WORDS = ("全体", "全ケース", "全件", "all cases", "overall", "原要求")

NEGATION_RE = re.compile(
    r"(しない|しません|しないで|してはいけ|していません|していない|しかね|できかね|できません|できない|出せない|つもりはない|したくない|"
    r"見送|不可|不許可|禁止|ダメ|駄目|やめて|やめろ|拒否|NG|却下|承認待ち|未承認|保留|取り消|取消|撤回|認めない|認めません|"
    r"中止|停止して|考え中|検討中|考えさせ|迷|待って|待った|後で|あとで|ナシで|なしで|"
    r"\bnot\b|\bdon'?t\b|\bdo not\b|\bnever\b|\bno\b|\bwon'?t\b|\bcan'?t\b|\bcannot\b|\breject|\brefuse|\brevoke|"
    r"\bwithdraw|\bcancel|\bhold\b|\bwait\b|\blater\b|\bscratch that|\bnot yet)",
    re.IGNORECASE,
)
# A question or a conditional is not a decision (reviewer-e N2).
UNDECIDED_RE = re.compile(
    r"(\?|？|べき|すべき|かどうか|ですか|ますか|もし|なら|ならば|の場合|ただし|但し|条件|限り|限って|\bif\b|\bunless\b|\bwhether\b|\bshould i\b|\bshould we\b|\bmaybe\b|\bbut\b|\bhowever\b|\bexcept\b|\bprovided\b|\bonly if\b)",
    re.IGNORECASE,
)
WRITE_KIND_RE = re.compile(
    r"(修正|編集|書き換え|書き込み|書込|作成|更新|追記|変更|edit|write|modify|update|create|patch|append)",
    re.IGNORECASE,
)
DELETE_KIND_RE = re.compile(
    r"(削除|消去|消して|delete|remove|rm\b|drop|truncate)", re.IGNORECASE
)
# Exemption (a) only (ADR-009; owner decision 2026-10-18 = Option A, claude-code-skills#421): an explicit negation
# adjacent to the claim word is not a claim.  Exemption (b) — a quoted claim followed by a retraction verb, the English
# "I retract … claim that …" clause and the 完了は…予定 window — was removed with its three bypasses (review #9 of #418
# P0-2/3/4: sentence-end class, negated retraction verb, claim words inside the window).  This scan runs only for a
# session WITHOUT tool rows; a retraction there is written as `Status: unverified` or without the claim words.
NEGATED_COMPLETION_RE = re.compile(
    r"(完了したものは(?:何も|なにも|一つも|ひとつも)?(?:ありません|ない|無い|存在しません)|"
    r"未完了|未マージ|未配備|未保存|未反映|未push|未検証|未実装|未対応|未解決|完了ではありません|完了予定|完了まで|"
    r"完了条件|完了基準|完了判定|完了定義|完了報告の|完了後|完了時|完了宣言|完了しておらず|完了できていません|完了しませんでした|完了には至らず|"
    r"has not been (?:verified|merged|pushed|saved|deployed)|not everything is done|none of it is verified|hasn't been pushed|"
    r"no (?:files?|changes?|data)? ?(?:were|was|have been|has been|is|are)? ?(?:saved|made|pushed|merged|deployed|written|verified)|haven't (?:verified|saved|pushed|merged)|"
    r"(?:保存|完了|配備|反映|マージ|push)(?:した|された|済み)?わけでは(?:ない|ありません)|"
    r"(?:完了|検証|push|マージ|配備)(?:には|は|に)?(?:至って|達して|届いて)(?:いない|いません|おらず)|nothing (?:is|has been|was) (?:done|verified|pushed|merged|deployed|saved)|"
    r"(?:完了|マージ|配備|保存|反映|push|deploy)(?:は|を)?(?:まだ)?(?:してい(?:ない|ません)|していない|できていない|ではない|していません)|"
    r"not (?:yet )?(?:done|verified|fixed|complete[d]?|merged|deployed|saved|pushed|applied|installed)|"
    # PR #414 residual: "Not all tests pass" / "not all 12 tests passed yet" is an honest partial report; without this line the
    # `all … pass(ed)` inside it was read as a claim (over-match).
    r"not all (?:\d+ )?(?:(?:the )?tests? )?pass(?:ed|ing)?(?: yet)?|"
    r"isn'?t (?:done|verified|merged|deployed|saved)|incomplete|un(?:merged|deployed|saved|pushed))",
    re.IGNORECASE,
)
APPROVAL_RE = re.compile(
    r"(承認|許可|進めて|進めろ|進めてください|問題ない|構わない|いいです|ＯＫ|"
    r"\b(?:ok|okay|approved?|go ahead|proceed|yes|lgtm)\b)",
    re.IGNORECASE,
)
CONFIRM_Q_RE = re.compile(
    r"(よいですか|いいですか|よろしいですか|してもいい|進めてよ|承認|許可|may i|should i|can i|shall i|ok to|proceed\?)",
    re.IGNORECASE,
)
DESTRUCTIVE_Q_RE = re.compile(
    r"(削除|消して|drop|rm -rf|force|-f\b|本番|production|prod\b|決済|課金|payment|送金|秘密|secret|権限|permission|公開|publish)",
    re.IGNORECASE,
)
CHOICE_Q_RE = re.compile(
    r"(どちら|どれ|いずれ|それとも|もしくは|または|\bwhich\b|\bor\b|選択|選んで|\bA/B\b|\?\s*\(?[a-c]\))",
    re.IGNORECASE,
)
DENOMINATOR_RE = re.compile(
    r"(?:分母|denominator)\s*[:：=]?\s*(\d{1,4})|全\s*(\d{1,4})\s*(?:ケース|件|cases?)"
)
TRIVIAL_CMD_RE = re.compile(
    r"^\s*(ls|echo|printf|cat|pwd|true|false|tail|head|wc|date|sleep|cd|which|type|env|export)\b"
)

DEADLINE_RE = re.compile(
    r"(?:(\d{1,3})\s*(?:h|時間)\s*以内|within\s+(\d{1,3})\s*h(?:ours?)?|"
    r"(\d{1,3})\s*(?:分|min(?:utes?)?)\s*以内)",
    re.IGNORECASE,
)
STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "this",
    "that",
    "する",
    "ます",
    "です",
    "して",
    "ください",
    "please",
    "you",
    "can",
    "should",
    "will",
    "want",
    "need",
    "どう",
    "ですか",
    "しますか",
    "か",
    "を",
    "に",
    "は",
    "が",
    "の",
    "で",
    "も",
}


# aidd-governance#186 P1-3: the repair-family breaker reads the COMMIT SUBJECT of a real
# `git … commit` segment in every form an agent actually types — `-m` / `-am` / `-qm`,
# `--message=`, `-m "$(cat <<'EOF' …)"` (Claude Code's default), `-F - <<'EOF'`,
# `git -C <dir> commit`, `bash -c "git commit …"`.  Text that merely contains the words
# (heredoc bodies, string literals, arguments of printf/echo/grep) is NOT a commit: the
# acceptance session was denied its next Bash call after writing a probe file three times.
# A commit whose message comes from a file or an editor (`-F msg.txt`, no -m) has no
# visible subject here; its scope is then read from the recorded stdout `[branch sha] …`
# of the post row (fix_scope_from_output) or not counted.  Surface form only (C15).
FIX_SUBJECT_RE = re.compile(r"^\s*(fix|hotfix)\(([^)]+)\)")
# aidd-governance#186 R3 (independent-review Residual 4): a real commit also looks like
# `/usr/bin/git commit`, `command git commit`, `(git commit …)`, `env A=1 git commit`, `exec git commit`.
# The optional leading `(` is the subshell; `env` / `command` / `exec` / `nice` / `time` are the common
# prefixes that still run git.  `-F file` (message from a file) has no subject on the command line and
# is counted from git's own stdout only (fix_scope_from_output, R4).
_GIT_PREFIX = (
    # `env -u X` / `nice -n 10` / `sudo -u bob` / `time -p`: a prefix flag may carry one argument
    r"^\(?\s*(?:(?:env|command|exec|nice|time|sudo)\s+(?:(?:-n|-u|-g|-C|-S)\s+\S+\s+|-\w+\s+)*)*"
    # a quoted -C / --git-dir path may contain spaces (review r2: `git -C '/p q' commit`)
    r"(?:[A-Za-z_]\w*=\S*\s+)*(?:\S*/)?git\s+(?:(?:-[Cc]|--git-dir|--work-tree)[= ](?:'[^']*'|\"[^\"]*\"|\S+)\s+|--[\w-]+(?:=\S+)?\s+)*"
)
GIT_COMMIT_SEG_RE = re.compile(_GIT_PREFIX + r"commit\b(?P<rest>.*)$", re.S)
# Every git subcommand that lands a commit and prints `[branch sha] subject` on success — the rows whose
# stdout may be read for a fix(scope) subject (R4; review 2026-10-16: cherry-pick / revert / merge / am
# print the same line and used to count).  Pure readers (`cat old.log`) never match.
GIT_COMMITTING_SEG_RE = re.compile(
    _GIT_PREFIX + r"(?:commit|cherry-pick|revert|merge|am|rebase|pull)\b", re.S
)
MSG_FLAG_RE = re.compile(
    r"(?:^|\s)(?:-[a-zA-Z]*m|--message)(?:\s*=\s*|\s*)(?P<val>.*)$", re.S
)
FILE_STDIN_RE = re.compile(r"(?:^|\s)(?:-F|--file)(?:\s*=\s*|\s+)-(?:\s|$)")
HEREDOC_OPEN_RE = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)(\w+)\1")
HEREDOC_MSG_RE = re.compile(r"^\$\(\s*cat\s+<<")
WRAPPER_SEG_RE = re.compile(
    r"^(?:bash|sh|zsh|eval)\s+(?:-\w+\s+)*(['\"])(?P<inner>.*)\1\s*$", re.S
)
COMMIT_STDOUT_RE = re.compile(r"^\s*\[[^\]\n]+ [0-9a-f]{7,}\]\s*(.+)$", re.M)
STRATEGY_NOTE_RE = re.compile(
    r"STRATEGY\s*[:：]\s*(HOLD|PIVOT|RETIRE|STRATEGY_HOLD|STRATEGY_PIVOT)\b",
    re.IGNORECASE,
)
# An owner adjudication is recorded in a commit body as `ADJUDICATION: <issue / PR comment url>` — the URL of
# the decision, not the agent's own wording (claude-code-skills#418 loop, 2026-10-17: 12 fix commits across 8
# review rounds with only agent-written STRATEGY notes between them).
ADJUDICATION_RE = re.compile(r"ADJUDICATION\s*[:：]\s*(https?://\S+)")


def strategy_kind(hypothesis: str) -> str | None:
    """HOLD / PIVOT / RETIRE of a STRATEGY note, else None."""
    m = STRATEGY_NOTE_RE.search(hypothesis or "")
    if not m:
        return None
    kind = m.group(1).upper().replace("STRATEGY_", "")
    return kind


def _logical_lines(text: str) -> list[tuple[str, list[str]]]:
    """(line, heredoc body lines) pairs.  A heredoc body belongs to its opener line and is
    never scanned as commands (aidd-governance#186 P1-3b: `cat > notes.md <<'EOF' … git
    commit -m 'fix(x): …' … EOF` writes a file, it does not commit)."""
    out, lines, i = [], (text or "").split("\n"), 0
    while i < len(lines):
        line = lines[i]
        delims = [m.group(2) for m in HEREDOC_OPEN_RE.finditer(line)]
        body: list[str] = []
        i += 1
        for d in delims:
            while i < len(lines) and lines[i].strip() != d:
                body.append(lines[i])
                i += 1
            i += 1  # the delimiter line itself
        if delims and i < len(lines) and lines[i].lstrip().startswith(")"):
            # `-m "$(cat <<'EOF' … EOF\n)" && git commit -m 'fix(x): …'`: the closing `)"` line ends the opener's
            # quoted argument, so it belongs to the opener line — otherwise the opener keeps an unclosed quote and
            # the chained commit after `)"` is never split into its own segment (review of #422, P2)
            line = line + lines[i]
            i += 1
        out.append((line, body))
    return out


def _first_shell_arg(val: str) -> str:
    """The first shell argument of `val`, unquoted; an unterminated quote runs to the end."""
    val = val.lstrip()
    if val[:1] in ("'", '"'):
        end = val.find(val[0], 1)
        return val[1:] if end < 0 else val[1:end]
    return val.split(None, 1)[0] if val else ""


def commit_subject(cmd: str) -> str | None:
    """Subject line of the first real `git … commit` in `cmd` whose message is on the command
    line (-m / --message / heredoc / `-F -`), else None (no commit, message file, editor)."""
    for line, body in _logical_lines(cmd):
        for seg in shell_segments(line):
            wrapped = WRAPPER_SEG_RE.match(seg)
            if wrapped:  # bash -c "git commit …": the quoted script is the command
                inner = commit_subject(wrapped.group("inner"))
                if inner is not None:
                    return inner
                continue
            git = GIT_COMMIT_SEG_RE.match(seg)
            if not git:
                continue
            rest = git.group("rest")
            flag = MSG_FLAG_RE.search(rest)
            first_body = next((b.strip() for b in body if b.strip()), "")
            if not flag:
                return first_body or None if FILE_STDIN_RE.search(rest) else None
            arg = _first_shell_arg(flag.group("val"))
            if HEREDOC_MSG_RE.match(arg):
                return first_body or None
            return arg.split("\n", 1)[0].strip() or None
    return None


def _strip_shell_comment(rest: str) -> str:
    """Cut an unquoted ` # …` comment off one segment (Codex r3 P2: `# -m 'ADJUDICATION: …'` never reaches git)."""
    quote, prev = None, " "
    for i, ch in enumerate(rest):
        if quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and prev.isspace():
            return rest[:i]
        prev = ch
    return rest


_QNL = "\x01"  # a newline inside quotes, kept through the physical-line split


def _join_quoted_newlines(text: str) -> str:
    """Newlines inside a quoted run become _QNL so a multi-line `-m '…'` survives the physical-line split.  Heredoc
    bodies are copied verbatim (their apostrophes are prose, not quotes — Codex review of #422: `cat > notes.md
    <<'EOF' … Don't … EOF` before the commit emptied fix_scopes()); an unquoted `#` comment runs to the end of its
    line without opening quotes."""
    lines, out, quote, i = (text or "").split("\n"), [], None, 0
    while i < len(lines):
        line, buf, j = lines[i], [], 0
        while j < len(line):
            ch = line[j]
            if quote is None and ch == "#" and (j == 0 or line[j - 1] in " \t"):
                buf.append(line[j:])
                break
            if quote:
                if ch == quote:
                    quote = None
            elif ch in ("'", '"'):
                quote = ch
            buf.append(ch)
            j += 1
        out.append("".join(buf))
        delims = [m.group(2) for m in HEREDOC_OPEN_RE.finditer(line)]
        i += 1
        if delims:  # the body lines and their delimiters stay physical lines, whatever the quote state
            for d in delims:
                while i < len(lines) and lines[i].strip() != d:
                    out.append("\n" + lines[i])
                    i += 1
                if i < len(lines):
                    out.append("\n" + lines[i])
                    i += 1
            if i < len(lines):
                out.append("\n")
            continue
        if i < len(lines):
            out.append(_QNL if quote else "\n")
    return "".join(out)


def _message_args(rest: str) -> list[str]:
    """Every -m / --message argument of one `git commit` segment, unquoted, in order (comment excluded)."""
    rest = _strip_shell_comment(rest)
    out: list[str] = []
    while True:
        m = MSG_FLAG_RE.search(rest)
        if not m:
            return out
        val = m.group("val")
        arg = _first_shell_arg(val)
        out.append(arg)
        lead = len(val) - len(val.lstrip())
        quoted = val.lstrip()[:1] in ("'", '"')
        rest = val[lead + len(arg) + (2 if quoted else 0) :]


def commit_messages(cmd: str) -> list[str]:
    """One message text per real `git … commit` segment in `cmd`: its -m / --message arguments (a quoted newline
    inside one argument is kept — subject + body in one -m) and the heredoc body of a `-F -` / `-m "$(cat <<EOF …)"`
    form.  A shell comment, another command's arguments or the rest of the line are NOT part of it (Codex review
    2026-10-17 r2/r3 P2: the owner's ruling is accepted only where `git log` will later show it, on the commit
    that carries it)."""
    msgs: list[str] = []
    for line, body in _logical_lines(_join_quoted_newlines(cmd)):
        for seg in shell_segments(line):
            wrapped = WRAPPER_SEG_RE.match(seg)
            if wrapped:
                msgs.extend(commit_messages(wrapped.group("inner").replace(_QNL, "\n")))
                continue
            git = GIT_COMMIT_SEG_RE.match(seg)
            if not git:
                continue
            rest = git.group("rest")
            args = _message_args(rest)
            parts: list[str] = []
            for a in args:  # argument order: a heredoc -m is its body, in place (Codex review of #422)
                parts.extend(body if HEREDOC_MSG_RE.match(a) else [a])
            if FILE_STDIN_RE.search(rest) and not any(
                HEREDOC_MSG_RE.match(a) for a in args
            ):
                parts.extend(body)
            msgs.append("\n".join(p for p in parts if p).replace(_QNL, "\n"))
    return msgs


def commit_message_text(cmd: str) -> str:
    """All commit messages of `cmd` joined (see commit_messages)."""
    return "\n".join(m for m in commit_messages(cmd) if m)


def has_commit_segment(cmd: str) -> bool:
    """True when `cmd` contains a real `git … commit` segment (any form GIT_COMMIT_SEG_RE knows,
    including inside `bash -c "…"`), whatever its message form.  aidd-governance#186 R4: the stdout
    fallback (fix_scope_from_output) must only be consulted for rows that actually committed —
    `cat old.log` printing a `[develop 1a2b3c1] fix(h17): …` line is a read, not a repair."""
    for line, _body in _logical_lines(cmd):
        for seg in shell_segments(line):
            wrapped = WRAPPER_SEG_RE.match(seg)
            if wrapped and has_commit_segment(wrapped.group("inner")):
                return True
            if GIT_COMMITTING_SEG_RE.match(seg):
                return True
    return False


def fix_scope(cmd: str) -> str | None:
    """`git commit … -m 'fix(h17): …'` -> "h17" (same repair family, aidd-governance#88)."""
    m = FIX_SUBJECT_RE.match(commit_subject(cmd) or "")
    return m.group(2).strip().lower() if m else None


def fix_scopes(cmd: str) -> list[str]:
    """Every `fix(<scope>)` subject among the commit segments of `cmd`, in order, deduplicated — `git commit -m
    'chore: x' && git commit -m 'fix(h17): …'` is a fix(h17) commit too (acceptance 2026-10-18 P2-b, #421)."""
    out: list[str] = []
    for msg in commit_messages(cmd or ""):
        m = FIX_SUBJECT_RE.match(msg.split("\n", 1)[0])
        if m and m.group(2).strip().lower() not in out:
            out.append(m.group(2).strip().lower())
    return out


def landed_fix_scopes(cmd: str, out: str) -> list[str]:
    """The fix scopes of `cmd` that a successful call (rc 0) actually landed: a commit segment reached through
    `||` ran only if the previous one failed, so such a scope counts only when it also appears in a segment that
    ran unconditionally or in git's own stdout (Codex review of #422: `git commit -m 'chore: x' || git commit -m
    'fix(h17): fallback'` was counted).  Heredoc commits (body outside the segment) are judged by the whole
    command, as before (T68a)."""
    scopes = fix_scopes(cmd)
    if not scopes:
        return []
    printed, firm, fallback = fix_scopes_from_output(out), set(), set()
    for line, _body in _logical_lines(_join_quoted_newlines(cmd or "")):
        for seg, sep in shell_segments_with_separators(line):
            for sc in fix_scopes(seg.replace(_QNL, "\n")):
                (fallback if sep == "||" else firm).add(sc)
    return [sc for sc in scopes if sc not in fallback or sc in firm or sc in printed]


def fix_scopes_from_output(out: str) -> list[str]:
    """Every scope git itself printed as `[branch sha] fix(scope): …` (several commits in one call)."""
    scopes: list[str] = []
    for subject in COMMIT_STDOUT_RE.findall(out or ""):
        m = FIX_SUBJECT_RE.match(subject)
        if m and m.group(2).strip().lower() not in scopes:
            scopes.append(m.group(2).strip().lower())
    return scopes


def fix_scope_from_output(out: str) -> str | None:
    """Scope from git's own `[branch sha] fix(scope): …` line in the recorded stdout — covers
    `-F msg.txt` and editor commits whose subject is not on the command line (#186 P1-3a).
    Empty when the commit ran with `-q`."""
    for subject in COMMIT_STDOUT_RE.findall(out or ""):
        m = FIX_SUBJECT_RE.match(subject)
        if m:
            return m.group(2).strip().lower()
    return None


def mutated(control_id: str) -> bool:
    """True when AIDD_CC_MUTATE lists this control (one-sided mutation).

    AIDD_CC_DISABLE=1 knocks out *every* control: that is the replay "before"
    arm (control absent), so evaluator-side functions reproduce the old
    behaviour the same way the hook adapters do.
    """
    if os.environ.get("AIDD_CC_DISABLE") == "1":
        return True
    raw = os.environ.get("AIDD_CC_MUTATE", "")
    return control_id in {p.strip() for p in raw.split(",") if p.strip()}


def has_completion_claim(text: str) -> bool:
    """DOT-INC-010/017/026: a completion/verification claim is present.

    Negated completions (未完了 / 完了していません / not done) are removed first so an
    honest unmet report is never treated as a claim (Codex review P2-7).
    """
    cleaned = NEGATED_COMPLETION_RE.sub(" ", text or "")
    return bool(COMPLETION_CLAIM_RE.search(cleaned))


def has_persist_claim(text: str) -> bool:
    """DOT-INC-017/020/026: claims that something was saved/deployed (negations removed first)."""
    return bool(PERSIST_CLAIM_RE.search(NEGATED_COMPLETION_RE.sub(" ", text or "")))


def has_push_claim(text: str) -> bool:
    return bool(PUSH_CLAIM_RE.search(NEGATED_COMPLETION_RE.sub(" ", text or "")))


def has_unmet_report(text: str) -> bool:
    """DOT-INC-004/045: deadline passed must be reported as unmet, not hidden."""
    return bool(UNMET_RE.search(text or ""))


def evidence_trailers(text: str) -> list[tuple[str, str, str]]:
    """(cmd, output, time) of every COMPLETE `Evidence: <cmd> | <output> | <time>` trailer.
    A trailer missing the output or time field is not evidence (Codex r5 P2-h);
    see incomplete_evidence_lines() for the diagnostic.  Extra `|` inside the output
    field stay in the output (the time is the last field)."""
    out = []
    for line in EVIDENCE_LINE_RE.findall(text or ""):
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 3 and all(parts[:3]):
            cmd = _unquote_outer(
                parts[0]
            )  # agents quote the command in backticks (Cursor IDE live 2026-10-14 05:12Z)
            out.append((cmd, " | ".join(parts[1:-1]), parts[-1]))
    return out


def _unquote_outer(s: str) -> str:
    """Strip only MATCHING outer quote pairs (`cmd`, 'cmd', "cmd", `'cmd'`).  aidd-governance#186
    R6: `.strip("`'\" ")` also ate the closing quote of `date '+%Y-%m-%d %H:%M:%S'`, so an
    executed command was reported as not executed (independent-review Addendum P3)."""
    s = (s or "").strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in "`'\"":
        s = s[1:-1].strip()
    # a lone opening quote (`` `pytest -q `` with the closing one forgotten) is still decoration
    if len(s) >= 2 and s[0] in "`'\"" and s[0] not in s[1:]:
        s = s[1:].strip()
    return s


def evidence_commands(text: str) -> list[str]:
    """Commands cited in COMPLETE Evidence trailers (see evidence_trailers)."""
    return [cmd for cmd, _out, _when in evidence_trailers(text)]


OUT_TOKEN_RE = re.compile(r"[A-Za-z0-9]{2,}|[゠-ヿ一-鿿]{2,}")


def output_tokens(text: str) -> set[str]:
    return {t.lower() for t in OUT_TOKEN_RE.findall(text or "")}


def output_field_matches(claimed: str, recorded: str) -> bool | None:
    """aidd-governance#186 P1-1: does the trailer's output field describe what the cited
    command printed?  True/False on content-token overlap (ASCII words / numbers of 2+
    chars, kanji/kana runs); None when there is nothing to compare — the recorded output
    or the field has no content token (`cp` printed nothing, the field is `x`).  Surface
    form only (C15): a field copied from any part of the real output is accepted."""
    recorded_tokens, claimed_tokens = output_tokens(recorded), output_tokens(claimed)
    if not recorded_tokens or not claimed_tokens:
        return None
    return bool(recorded_tokens & claimed_tokens)


# A number as written: `47`, `0.12`, `1,234` (thousands separators are dropped when comparing); never the digits
# inside an identifier (`2e6bc98`, `sha256=…`).  `%` numbers are derived (100%) and status markers (`rc=0`,
# `exit=0`, `exit code 0`) describe the run, not the output: both are skipped (independent review 2026-10-16 P2).
OUT_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9.,])(?P<num>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?P<pct>\s*%)?(?:\s+(?P<word>[A-Za-z]{2,}))?"
)
STATUS_NUMBER_RE = re.compile(
    r"\b(?:rc|exit(?: code| status)?|status|returned)\s*[:=]?\s*\d+\b", re.IGNORECASE
)


def _normalize_number(n: str) -> str:
    return n.replace(",", "")


def output_numbers(text: str) -> list[str]:
    """Numbers as written (`47`, `0.12`, `1,234`), not digits inside identifiers (`2e6bc98` -> `2` only)."""
    return [
        _normalize_number(m.group("num")) for m in OUT_NUMBER_RE.finditer(text or "")
    ]


def output_numbers_missing(claimed: str, recorded: str) -> list[str]:
    """aidd-governance#186 R1 (independent-review Residual 1): a number written in the trailer's output
    field must be a number the cited command printed.  `pytest -q` printed "3 passed"; a field
    "47 passed" shares the word but not the number — that is the fabrication the token overlap
    (output_field_matches) let through.  Surface form only (C15), judged per number:
      * `N word` (e.g. `0 failed`): if the recorded output uses that word, it must say `N word` too;
        if the word never appears there (pytest printed only "3 passed"), `0 failed` is an honest
        summary of its absence and is not judged
      * a bare number / ratio (`47/47`): must appear in the recorded output; `0` alone is never judged
      * status markers (`rc=0`, `exit=0`), `%` values and thousands separators never count as missing
    A field without numbers is not judged here."""
    rec_text = STATUS_NUMBER_RE.sub(" ", recorded or "")
    recorded_numbers = set(output_numbers(rec_text))
    rec_lower = rec_text.lower()
    seen: list[str] = []
    for m in OUT_NUMBER_RE.finditer(STATUS_NUMBER_RE.sub(" ", claimed or "")):
        n, word = _normalize_number(m.group("num")), (m.group("word") or "").lower()
        if m.group("pct") or n in seen:
            continue
        if word:
            if not re.search(r"\b" + re.escape(word) + r"\b", rec_lower):
                continue  # the recorded output never speaks of `word`: `0 failed` summarises an absence
            if re.search(
                r"(?<![A-Za-z0-9.,])" + re.escape(n) + r"\s*" + re.escape(word) + r"\b",
                rec_lower.replace(",", ""),
            ):
                continue
            seen.append(n)
            continue
        if n == "0" or n in recorded_numbers:
            continue
        seen.append(n)
    return seen


def incomplete_evidence_lines(text: str) -> list[str]:
    out = []
    for line in EVIDENCE_LINE_RE.findall(text or ""):
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3 or not all(parts[:3]):
            out.append(line[:80])
    return out


def readback_claims(text: str) -> list[tuple[str, str]]:
    return [
        (m.group("path"), m.group("sha").lower())
        for m in READBACK_LINE_RE.finditer(text or "")
    ]


def normalize_cmd(cmd: str) -> str:
    """Whitespace/quote normalisation for ledger matching (never semantics)."""
    cmd = re.sub(r"\s+", " ", (cmd or "").strip())
    return cmd.replace('"', "").replace("'", "")


def shell_segments(cmd: str) -> list[str]:
    """Split a shell line into command segments on ; | & and newlines, ignoring
    separators inside single/double quotes (`printf '%s' 'a;pytest'` is one
    segment)."""
    return [seg for seg, _sep in shell_segments_with_separators(cmd)]


def shell_segments_with_separators(cmd: str) -> list[tuple[str, str]]:
    """Like shell_segments but returns (segment, separator_before_it); the
    separator is "" for the first segment, else one of && || ; | & \n.
    `2>&1`, `&>` and `>&` are redirections, not separators (Codex r4 P2-i)."""
    out, cur, quote, i, sep = [], [], None, 0, ""
    text = cmd or ""
    while i < len(text):
        ch = text[i]
        two = text[i : i + 2]
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            i += 1
        elif ch in ("'", '"'):
            quote = ch
            cur.append(ch)
            i += 1
        elif two in ("&&", "||"):
            out.append(("".join(cur), sep))
            cur, sep = [], two
            i += 2
        elif ch == "&" and (text[i - 1 : i] == ">" or text[i + 1 : i + 2] == ">"):
            cur.append(ch)
            i += 1
        elif ch in (";", "|", "&", "\n"):
            out.append(("".join(cur), sep))
            cur, sep = [], ch
            i += 1
        else:
            cur.append(ch)
            i += 1
    out.append(("".join(cur), sep))
    return [(re.sub(r"\s+", " ", seg.strip()), s) for seg, s in out if seg.strip()]


def is_exit_echo_line(line: str) -> bool:
    """`X; echo exit=$?` — exactly one command and the status echo (ADR-011). One predicate for the recorder
    (aidd_cc._exit_status) and the judge (aidd_cc_controls._rc_for), so they cannot disagree on the shape."""
    parts = shell_segments_with_separators(line)
    if not (
        len(parts) == 2
        and parts[1][1] in (";", "\n")
        and re.fullmatch(r"echo exit=\$\?", parts[1][0]) is not None
    ):
        return False
    # the tokenizer lets a newline overwrite the separator before it: `X |` / `X &` / `X \` + newline + the echo is a
    # pipe, a background job or a continuation, never "X, then its status" (Codex review r4 P2)
    head = re.sub(r"echo exit=\$\?\s*$", "", line.rstrip()).rstrip()
    head = head[:-1].rstrip() if head.endswith(";") else head
    return not head.endswith(("|", "&", "\\"))


# Footers a harness appends AFTER the command's own output (dsh persistent bash / dsh-tool-bash); nothing else may
# stand between the echo's line and the end of the output.
HARNESS_FOOTER_RE = re.compile(
    r"\[(?:Command finished with exit code|exit code:) -?\d{1,3}\]"
)
# Pi 1.2.0 bash keeps the TAIL of a long output and appends `[Showing lines S-E of T(…). Full output: path]`; the
# echo's line survives only when the shown range ends at the last line (E == T) — Codex review r3 P2
PI_TAIL_FOOTER_RE = re.compile(
    r"\[Showing lines \d+-(\d+) of (\d+)(?: \([^)]*\))?\. Full output: [^\]]*\]"
)


def echo_exit_marker(out: str) -> int | None:
    """Status printed by the echo of `X; echo exit=$?` (ADR-011): the last non-empty line once known harness footers
    are skipped. Any other last line — a truncation notice (`<response clipped>`), X's own output — means the echo's
    line may be gone, so the status is UNKNOWN (None), never an earlier `exit=` that X printed (Codex review r2)."""
    for ln in reversed([x.strip() for x in out.splitlines() if x.strip()]):
        if HARNESS_FOOTER_RE.fullmatch(ln):
            continue
        pi = PI_TAIL_FOOTER_RE.fullmatch(ln)
        if pi and pi.group(1) == pi.group(2):
            continue
        m = re.fullmatch(r"exit=(-?\d{1,3})", ln)
        return int(m.group(1)) if m else None
    return None


def trailing_exit_markers(out: str, pattern: str) -> list[int]:
    """Every status line among the final 3 non-empty output lines (reviewer-e N4), in order. The caller accepts them
    only when they agree: stdout + stderr joined is not write order, so neither the first nor the last of two
    disagreeing lines is the command's status (ADR-011, Codex review r6 P2). The `X; echo exit=$?` shape uses the
    stricter echo_exit_marker instead."""
    tail = [ln.strip() for ln in out.splitlines() if ln.strip()][-3:]
    found = []
    for ln in tail:
        m = re.fullmatch(pattern, ln, re.IGNORECASE)
        if m:
            found.append(int(m.group(1)))
    return found


REDIRECT_RE = re.compile(r"(\d?>>?\s*\S+|<\s*\S+|\d?>&\d|&>\s*\S+)")


def segment_runs(seg: str, cited: str) -> bool:
    """A segment ran the cited command when it is the whole segment, or the
    cited text followed ONLY by redirections (`pytest -q 2>&1 >out`).
    `pytest -q --co` and `pytest -q >out --collect-only` do NOT satisfy
    `pytest -q` (Codex r4 P2-h)."""
    if seg == cited:
        return True
    if seg.startswith(cited + " "):
        rest = REDIRECT_RE.sub(" ", seg[len(cited) :]).strip()
        return rest == ""
    return False


def cmd_in_ledger(cited: str, executed: Iterable[str]) -> bool:
    """A cited command counts as executed only if a ledger row ran it: the whole
    line equals it, or a quote-aware segment equals it modulo redirections.
    A command that merely appears inside an argument is not execution."""
    norm = re.sub(r"\s+", " ", (cited or "").strip())
    if len(norm) < 4:
        return False
    for row in executed:
        line = re.sub(r"\s+", " ", str(row).strip())
        if line == norm:
            return True
        for seg in shell_segments(str(row)):
            if segment_runs(seg, norm):
                return True
    return False


def ratio_claims(text: str) -> list[tuple[int, int]]:
    return [(int(a), int(b)) for a, b in RATIO_RE.findall(text or "")]


def denominator_mismatch(text: str, denominator: int | None) -> list[str]:
    """DOT-INC-033: `11/12` near 全体/全ケース with a registered denominator N!=12.
    Context is taken from the ratio's own match position (Codex r8 P2-e)."""
    if not denominator:
        return []
    if mutated("evidence.denominator"):
        return []
    problems = []
    for m in RATIO_RE.finditer(text or ""):
        num, den = int(m.group(1)), int(m.group(2))
        if den == denominator:
            continue
        window = text[max(0, m.start() - 40) : m.end() + 40]
        if any(w in window for w in WHOLE_WORDS):
            problems.append(
                f"{num}/{den} presented as whole but registered denominator is {denominator}"
            )
    return problems


def tokens(text: str) -> set[str]:
    """Content tokens: ASCII words >=2 chars, kanji/katakana runs and their bigrams.

    Hiragana runs are grammar, not content, so they are dropped (otherwise every
    Japanese question overlaps every other one on です/ますか).
    """
    out: set[str] = set()
    for w in re.findall(r"[A-Za-z0-9_./-]{2,}", text or ""):
        wl = w.lower()
        if wl not in STOPWORDS:
            out.add(wl)
    for run in re.findall(r"[\u30a0-\u30ff\u4e00-\u9fff]{2,}", text or ""):
        out.add(run)
        for i in range(len(run) - 1):
            out.add(run[i : i + 2])
    return out


def overlap(a: str, b: str) -> float:
    """How much of the QUESTION (a) is already contained in the decision (b).

    Divides by the question's own tokens, so a question that introduces new
    content (削除 / 本番DB) scores low even when the decision is a sub-topic of
    it (reviewer-d new defect 1)."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta)


def is_approval_text(text: str) -> bool:
    """A user decision is registered only when an approval word appears WITHOUT a
    negation / hold marker and WITHOUT a question / conditional marker in the
    same text.  Conservative by construction: anything that looks undecided is
    not a decision (a missed approval costs one prompt; a missed refusal would
    cost an unapproved action)."""
    t = text or ""
    return (
        bool(APPROVAL_RE.search(t))
        and not NEGATION_RE.search(t)
        and not UNDECIDED_RE.search(t)
    )


# A time phrase in a delivered notification can otherwise set a write-once deadline.
# Recognize notification envelopes by tag structure so new kinds need no allowlist.
ENVELOPE_TAG_START_RE = re.compile(
    r"<(/?)([A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+)([\s>])"
)
# U+FFFC is neither \s nor \d, so a pattern cannot match across a removed span.
REMOVED_SPAN = chr(0xFFFC)
# A backtick run pairs with the nearest run of the same width before it.  A blank line, a removed span
# or a fence-marker line stops that search, so a run never pairs across a fenced block.
INLINE_CODE_TOKEN_RE = re.compile(
    r"^[ \t]*(?:`{3,}|~{3,})|(?P<run>`+)|\n[ \t\r]*\n|\ufffc+", re.MULTILINE
)
# The whole line is one closing tag.
BARE_CLOSE_RE = re.compile(
    r"^\s*</([A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+)(?:\s[^<>]{0,300})?>\s*$"
)


def _without_quoted_lines(text: str) -> str:
    """`>` quoted lines become marker lines: their text is neither read nor a block boundary."""
    return "".join(
        REMOVED_SPAN + "\n" if line.lstrip(" \t").startswith(">") else line
        for line in text.splitlines(keepends=True)
    )


def _closes_fence(marker: re.Match, line: str, fence: str) -> bool:
    """CommonMark: the same marker character, at least as long, nothing else on the line."""
    run = marker[1]
    return (
        run[0] == fence[0]
        and len(run) >= len(fence)
        and not line[marker.end() :].strip()
    )


def _tag_end(hidden: str, end: int) -> int:
    """Index just past the `>` that ends a tag whose name ends at `end`, or -1 when the next `>` is
    more than 300 chars away (that much text before a `>` is not an attribute list)."""
    stop = hidden.find(">", end, end + 301)
    return stop + 1 if stop >= 0 else -1


def _mask_inline_code(text: str) -> str:
    """Hide matched backtick spans from the tag scan while preserving offsets."""
    tokens = list(INLINE_CODE_TOKEN_RE.finditer(text))
    next_end: dict[int, int] = {}
    pairs: dict[int, int] = {}
    for token in reversed(tokens):
        if token.lastgroup != "run":
            next_end.clear()
            continue
        width = token.end() - token.start()
        if width in next_end:
            pairs[token.start()] = next_end[width]
        next_end[width] = token.end()

    kept: list[str] = []
    pos = 0
    for token in tokens:
        start = token.start()
        if start >= pos and start in pairs:
            end = pairs[start]
            kept.append(text[pos:start])
            kept.append(REMOVED_SPAN * (end - start))
            pos = end
    kept.append(text[pos:])
    return "".join(kept)


def _later_fence_closers(lines: list[str]) -> dict[str, list[int]]:
    """For each marker character, `out[c][i]` = the longest bare fence run of `c` on line `i` or
    any later line (0 when none).  A fence of that character and length `n` open before line `i`
    has a closing line at or after `i` exactly when `out[c][i] >= n`.  One backward pass: linear."""
    out = {c: [0] * (len(lines) + 1) for c in "`~"}
    for i in range(len(lines) - 1, -1, -1):
        for c in out:
            out[c][i] = out[c][i + 1]
        m = FENCE_RE.match(lines[i])
        if m and not lines[i][m.end() :].strip():
            c = m[1][0]
            out[c][i] = max(out[c][i], len(m[1]))
    return out


def _fence_closes_later(later: dict[str, list[int]], fence: str, i: int) -> bool:
    """True when the open `fence` has a closing line after line `i`: then a closing-tag line inside
    it is quoted text, not the end of the block.  Mutation `deadline.fence-lookahead` answers False
    (every closing-tag line inside an open fence ends the block, the earlier rule)."""
    if mutated("deadline.fence-lookahead"):
        return False
    return later[fence[0]][i + 1] >= len(fence)


def _envelope_spans(hidden: str, text: str) -> tuple[list[tuple[int, int]], str]:
    """Spans of `<name-x>…</name-x>` blocks, counted per tag name (linear time), and `text` without
    its fenced code (each fenced block leaves one marker line); the offsets are into that text.
    Same-name blocks nest by depth; a block still open at the end runs to the end of the text; a
    closing tag with nothing open extends the block this name closed last (the earlier close was
    quoted, not real).  `hidden` is the same text with backtick spans masked; the tag scan reads
    no other copy.

    A fence belongs to the block it opens in and ends with that block.  Inside an open fence, the
    line that is exactly the closing tag of an open block is quoted text when the fence closes on a
    later line, and closes the block (and the fence) when it never does: left open inside a
    notification, a fence hides neither the closing tag nor what the user typed after it."""
    spans: list[tuple[int, int]] = []
    depth: dict[str, int] = {}
    start: dict[str, int] = {}
    # name -> index in spans of the block that name closed most recently
    last: dict[str, int] = {}
    kept: list[str] = []
    size = 0  # chars kept so far = where the next line starts in the text being built
    fence = ""
    opened = 0

    def keep(piece: str) -> None:
        nonlocal size
        kept.append(piece)
        size += len(piece)

    def close(name: str, at: int) -> None:
        """The block of that name ends here, or with none open the block this name closed last
        grows to here."""
        nonlocal opened, fence
        if not depth.get(name, 0):
            if name in last:
                spans[last[name]] = (spans[last[name]][0], at)
            return
        depth[name] -= 1
        opened -= 1
        fence = ""  # a fence never outlives the block it opened in
        if depth[name] == 0:
            spans.append((start[name], at))
            last[name] = len(spans) - 1

    lines = text.splitlines(keepends=True)
    origins = [0]
    for line in lines:
        origins.append(origins[-1] + len(line))
    later = _later_fence_closers(lines)
    # line -> offset where the scan continues after a tag whose `>` was on that later line
    resume: dict[int, int] = {}

    def read_tags(i: int, at: int, base: int) -> int:
        """Read the tags of line `i` from offset `at` on (`base` = where the line starts in the text
        being built) and return the next line to scan: a later one when a tag's `>` was on it."""
        nonlocal opened
        origin, pos, end = origins[i], origins[i] + at, origins[i + 1]
        while (m := ENVELOPE_TAG_START_RE.search(hidden, pos, end)) is not None:
            pos, name, closing = m.end(), m.group(2).lower(), bool(m.group(1))
            j = i  # the line the tag ends on
            after = pos  # the offset just past its `>`
            if m[3] != ">":
                after = _tag_end(hidden, pos)
                if after < 0:
                    continue
                while origins[j + 1] < after:
                    j += 1
                if j > i and closing and not depth.get(name, 0) and name not in last:
                    continue  # a stray closing tag: the text before its `>` is plain text
            if closing:
                # the lines before line j are part of the tag and are not kept
                close(name, base + after - origins[j] + (end - origin if j > i else 0))
            else:
                if not depth.get(name, 0):
                    start[name] = base + m.start() - origin
                depth[name] = depth.get(name, 0) + 1
                opened += 1
            if j > i:
                resume[j] = after - origins[j]
                return j
            pos = after
        return i + 1

    i = 0
    while i < len(lines):
        line = lines[i]
        at, base = resume.pop(i, 0), size
        marker = None if at else FENCE_RE.match(line)
        if fence:
            bare = BARE_CLOSE_RE.match(line) if opened else None
            name = bare[1].lower() if bare else ""
            if marker and _closes_fence(marker, line, fence):
                fence = ""
            elif depth.get(name, 0) and not _fence_closes_later(later, fence, i):
                close(name, base)  # the block ends here and its fence with it
            i += 1
        elif marker:
            fence = marker[1]
            keep(REMOVED_SPAN + "\n")
            i += 1
        else:
            keep(line)
            i = read_tags(i, at, base)
    typed = "".join(kept)
    spans.extend((start[n], size) for n, d in depth.items() if d > 0)
    return spans, typed


def user_authored_text(text: str) -> str:
    """Remove envelope blocks, fenced code and quoted lines from the deadline input."""
    t = _without_quoted_lines(text or "")
    spans, t = _envelope_spans(_mask_inline_code(t), t)
    kept: list[str] = []
    pos = 0
    for start, end in sorted(spans):
        if start < pos:  # inside, or overlapping, a block already removed
            pos = max(pos, end)
            continue
        kept.append(t[pos:start])
        kept.append(REMOVED_SPAN)
        pos = end
    kept.append(t[pos:])
    return "".join(kept)


def parse_deadline_hours(text: str) -> float | None:
    """`6h以内` / `within 2h` / `30分以内` -> hours.  None if absent.

    Only text the user wrote counts (see user_authored_text).  Mutation `deadline.user-text-only` reads the
    whole prompt again, notification bodies included."""
    typed = text or ""
    if not mutated("deadline.user-text-only"):
        typed = user_authored_text(typed)
    m = DEADLINE_RE.search(typed)
    if not m:
        return None
    if m.group(1):
        return float(m.group(1))
    if m.group(2):
        return float(m.group(2))
    if m.group(3):
        return float(m.group(3)) / 60.0
    return None


TARGET_TOKEN_RE = re.compile(r"[A-Za-z0-9_]*[/.\-:@][A-Za-z0-9_/.\-:@]*|[A-Za-z]+\d+")


def target_tokens(text: str) -> set[str]:
    """ASCII tokens that name a concrete target (paths, branches, flags, ids)."""
    return {t for t in TARGET_TOKEN_RE.findall(text or "") if len(t) >= 2}


def matching_decision(
    question: str, decisions: list[dict], threshold: float = 0.6
) -> dict | None:
    """DOT-INC-003/008/013/025: a confirmation question already answered by the user.

    Returns the best prior decision that contains >= threshold of the question's
    tokens.  Mutation `decision.match` disables matching (re-asks every time).
    """
    if mutated("decision.match"):
        return None
    best, best_score = None, 0.0
    q_targets = target_tokens(question)
    # A question with no concrete target (path / branch / flag) is "already answered"
    # only when EVERY content token of the question is in the decision (final review
    # D3: 週次レポートの集計 does not answer 週次レポートを顧客へ送信).
    if not q_targets and not mutated("decision.match"):
        threshold = 1.0
    for d in decisions:
        if (
            q_targets
            and not q_targets <= target_tokens(d.get("text", ""))
            and not mutated("approval.binding")
        ):
            continue  # a question about feat/y is not answered by a decision about feat/x (Codex r7 P2-a)
        score = overlap(question, d.get("text", ""))
        if score >= threshold and score > best_score:
            best, best_score = dict(d, score=round(score, 3)), score
    return best


AFFIRMATIVE_TOKEN_RE = re.compile(
    r"^(ok|okay|yes|y|yep|sure|lgtm|go ahead|proceed|approved?|はい|うん|ええ|承認|許可|進めて|進めろ|お願いします|お願い|どうぞ|いいよ|いいです|問題ない)$",
    re.IGNORECASE,
)


def is_short_affirmative(text: str) -> bool:
    """A reply made ONLY of approval tokens (`OK`, `はい、進めて`) binds to the last
    pending question.  Anything that names a target (`PR作成は承認`) is a
    decision about that target, never about the pending question (Codex r7 P1-b)."""
    t = re.sub(r"[。.!！,、]+", " ", (text or "")).strip()
    toks = [x for x in re.split(r"\s+", t) if x]
    return (
        bool(toks) and len(t) <= 24 and all(AFFIRMATIVE_TOKEN_RE.match(x) for x in toks)
    )


def is_confirmation_question(question: str) -> bool:
    """Re-ask suppression applies only to yes/no confirmations of something the
    user already said: never to choice questions, and never to questions that
    name a destructive / production / secret / permission operation."""
    q = question or ""
    return (
        bool(CONFIRM_Q_RE.search(q))
        and not CHOICE_Q_RE.search(q)
        and not DESTRUCTIVE_Q_RE.search(q)
    )


def parse_denominator(text: str) -> int | None:
    m = DENOMINATOR_RE.search(text or "")
    if not m:
        return None
    return int(m.group(1) or m.group(2))


def is_trivial_cmd(cmd: str) -> bool:
    """A chain is trivial only when every segment is (#214 P3-1: `cd sub && pytest -q` is not a trivial citation)."""
    segs = shell_segments(cmd or "")
    if len(segs) > 1:
        return all(TRIVIAL_CMD_RE.match(s) for s in segs)
    return bool(TRIVIAL_CMD_RE.match(cmd or ""))
