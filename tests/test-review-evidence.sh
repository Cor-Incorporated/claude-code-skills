#!/usr/bin/env bash
# Review-Evidence v1 の塊を数える部分の試験。
#
#   a. scripts/lib/review_evidence.py — 単体。どの塊が数えられ、どれが拒まれるか。
#   b. scripts/check-pr-reviews.sh の Source 4 — 結合。gh を一時 dir の偽物に差し替える。
#   c. 赤の確かめ（結合）。Source 4 やエラー処理を壊した写しを走らせる。
#   d. 赤の確かめ（単体）。review_evidence.py の規則を 1 つずつ壊すと a が落ちる。
#   e. 静的な確かめ。結果ファイルの受け渡しと、塊のキー一覧を現版と変異版で見る。
#
# 偽物の gh は `--jq` の式を実物の jq で評価する（gh と同じ式を通すため）。jq が無い環境では
# b と c は走らず SKIP として数える。実ネットワークも実行者の gh 認証も使わない: 偽物が
# 作れないとき、PATH の先頭の gh が偽物でないときは、何も走らせずに終わる（exit 1）。
set -uo pipefail
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# REVIEW_EVIDENCE_TOOL は節 d がこの試験自身を巻き返すときの差し込み口。通常は使わない。
TOOL="${REVIEW_EVIDENCE_TOOL:-$ROOT/scripts/lib/review_evidence.py}"
CHECK="$ROOT/scripts/check-pr-reviews.sh"
UNDER_TEST="$CHECK"
SH=bash
PASS=0
FAIL=0
SKIP=0
ok() { echo "PASS: $1"; PASS=$((PASS + 1)); }
bad() { echo "FAIL: $1"; echo "    $2"; FAIL=$((FAIL + 1)); }
skip() { echo "SKIP: $1"; SKIP=$((SKIP + 1)); }
# flat <text> — one line, cut at 600 characters, for failure messages
flat() { printf '%s' "$1" | tr '\n' '|' | cut -c1-600; }
# FOCUS — REVIEW_EVIDENCE_FOCUS に検査名の一部を入れると、その部分文字列を含む名前の検査だけを
# 走らせる。節 d が変異ごとに、落ちるはずの検査 1 つだけを巻き返すのに使う。通常は空（全部走る）。
FOCUS="${REVIEW_EVIDENCE_FOCUS:-}"
# focused <name> — その検査を走らせるとき 0
focused() { [ -z "$FOCUS" ] || grep -qF -- "$FOCUS" <<<"$1"; }

SB=$(mktemp -d) || exit 1
trap 'rm -rf "$SB"' EXIT

if ! command -v python3 >/dev/null 2>&1; then
    bad "python3 is required" "scripts/lib/review_evidence.py could not run"
    echo "---"
    echo "pass=$PASS fail=$FAIL skip=$SKIP"
    exit 1
fi
if command -v jq >/dev/null 2>&1; then HAVE_JQ=1; else HAVE_JQ=0; fi

# ---------------------------------------------------------------------------------------------
echo "=== a. review_evidence.py（単体）==="
HEAD=0123456789abcdef0123456789abcdef01234567
OTHER=1111111111111111111111111111111111111111
UPPER=0123456789ABCDEF0123456789ABCDEF01234567
IDEO=$'\u3000' # 全角空白 (U+3000)。ASCII の空白だけを見る版は、これを「値が在る」と数える。
NBSP=$'\u00a0' # no-break space (U+00A0)
ZWSP=$'\342\200\213' # zero-width space (U+200B)

# block [Key=VALUE | omit=KEY]... — 数える塊（GLM が書き、Codex が読む、head 一致）を組み立てる。
# 引数は 1 行の差し替え。omit=KEY はその行を落とす。Same-Vendor-Reason は指定したときだけ末尾に付く。
block() {
    local kv key i found
    local -a rows=(
        "Review-Evidence=v1"
        "Reviewer-Tool=codex"
        "Reviewer-Model=gpt-5"
        "Author-Model=glm-5.4"
        "Reviewed-Head=${HEAD}"
        "Reviewed-At=2026-12-06T00:00:00Z"
        "Read-Only=codex-sandbox=read-only"
        "Findings=critical=0 high=0 medium=0 low=0"
    )
    local omit=""
    for kv in "$@"; do
        key="${kv%%=*}"
        case "$key" in
            omit) omit="${kv#omit=}" ;;
            Same-Vendor-Reason) rows+=("$kv") ;;
            *)
                found=0
                for i in "${!rows[@]}"; do
                    if [ "${rows[$i]%%=*}" = "$key" ]; then rows[i]="$kv"; found=1; fi
                done
                if [ "$found" -ne 1 ]; then
                    echo "block: unknown key: $key" >&2
                    return 1
                fi
                ;;
        esac
    done
    for kv in "${rows[@]}"; do
        key="${kv%%=*}"
        if [ "$key" != "$omit" ]; then
            printf '%s: %s\n' "$key" "${kv#*=}"
        fi
    done
}

# run_tool [tool args...] — TEXT を stdin に流す。OUT (stdout), ERR (stderr), RC を残す。
run_tool() {
    local rc=0
    OUT=$(printf '%s\n' "$TEXT" | python3 -I "$TOOL" "$@" 2>"$SB/tool.err") || rc=$?
    ERR=$(cat "$SB/tool.err")
    RC=$rc
}
# both_out — OUT と ERR を繋いだ物（理由の文はどちらに載っていてもよい）
both_out() { printf '%s\n%s\n' "$OUT" "$ERR"; }

# assert_result <name> <counted> <rejected> [reason substring] — 直近の実行。
# 件数の行、塊ごとの行の本数 (counted + rejected)、exit (1 件以上で 0、0 件で 3) を見る。
assert_result() {
    local name="$1" want_counted="$2" want_rejected="$3" want_reason="${4:-}" want_rc=0 lines
    focused "$name" || return 0
    if [ "$want_counted" -eq 0 ]; then want_rc=3; fi
    lines=$(grep -cE '^(counted|rejected): ' <<<"$OUT")
    if [ "$RC" -eq "$want_rc" ] \
        && grep -qx "review-evidence counted=${want_counted} rejected=${want_rejected}" <<<"$OUT" \
        && [ "$lines" -eq $((want_counted + want_rejected)) ] \
        && { [ -z "$want_reason" ] || both_out | grep -qF -- "$want_reason"; }; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}), block lines=${lines} (want $((want_counted + want_rejected))); output: $(flat "$OUT")"
    fi
}

# assert_rc <name> <rc> [substring of OUT or ERR]
assert_rc() {
    local name="$1" want_rc="$2" want="${3:-}"
    focused "$name" || return 0
    if [ "$RC" -eq "$want_rc" ] && { [ -z "$want" ] || both_out | grep -qF -- "$want"; }; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}); output: $(flat "$OUT")"
    fi
}

# assert_line <name> <rc> <exact line of OUT>
assert_line() {
    local name="$1" want_rc="$2"
    focused "$name" || return 0
    if [ "$RC" -eq "$want_rc" ] && grep -qxF -- "$3" <<<"$OUT"; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}); stdout should have the line: $3; output: $(flat "$OUT")"
    fi
}

# assert_absent <name> <rc> <text that must not be in OUT>
assert_absent() {
    local name="$1" want_rc="$2"
    focused "$name" || return 0
    if [ "$RC" -eq "$want_rc" ] && ! grep -qF -- "$3" <<<"$OUT"; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}); stdout should not contain: $3; output: $(flat "$OUT")"
    fi
}

# assert_err <name> <rc> <the one line that ERR must be>
assert_err() {
    local name="$1" want_rc="$2"
    focused "$name" || return 0
    if [ "$RC" -eq "$want_rc" ] && [ "$ERR" = "$3" ]; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}); stderr should be exactly: $3; stderr: $(flat "$ERR")"
    fi
}

# expect_* <name> <expected...> [tool args...] — TEXT を stdin に流して tool args で走らせ、
# 直近の結果を assert_* で見る。
expect_result() {
    local name="$1" want_counted="$2" want_rejected="$3" want_reason="${4:-}"
    shift 4
    focused "$name" || return 0
    run_tool "$@"
    assert_result "$name" "$want_counted" "$want_rejected" "$want_reason"
}
expect_rc() {
    local name="$1" want_rc="$2" want="${3:-}"
    shift 3
    focused "$name" || return 0
    run_tool "$@"
    assert_rc "$name" "$want_rc" "$want"
}
expect_line() {
    local name="$1" want_rc="$2" line="$3"
    shift 3
    focused "$name" || return 0
    run_tool "$@"
    assert_line "$name" "$want_rc" "$line"
}
expect_absent() {
    local name="$1" want_rc="$2" text="$3"
    shift 3
    focused "$name" || return 0
    run_tool "$@"
    assert_absent "$name" "$want_rc" "$text"
}

# expect_block <name> <counted> <rejected> <reason substring or ""> [block args...]
expect_block() {
    local name="$1" want_counted="$2" want_rejected="$3" want_reason="$4"
    shift 4
    focused "$name" || return 0
    if ! TEXT="$(block "$@")"; then
        bad "$name" "the block helper refused the arguments"
        return
    fi
    run_tool --head "$HEAD"
    assert_result "$name" "$want_counted" "$want_rejected" "$want_reason"
}

# expect_run <name> <counted> <rejected> [reason substring] — TEXT に合わせて直近の結果を見る
expect_run() {
    focused "$1" || return 0
    run_tool --head "$HEAD"
    assert_result "$1" "$2" "$3" "${4:-}"
}

# expect_text <name> <text> <counted> <rejected> [reason substring]
expect_text() {
    focused "$1" || return 0
    TEXT="$2"
    expect_run "$1" "$3" "$4" "${5:-}"
}

echo "--- 数える条件 ---"
expect_block "counted: another vendor reviews the commit, head matches" 1 0 \
    "vendors differ: reviewer gpt-5, openai, author glm-5.4, zhipu"
expect_block "counted: same vendor, another model, reason given" 1 0 "Same-Vendor-Reason is given" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review Reviewer-Model=glm-4.6 \
    "Same-Vendor-Reason=fresh session"
expect_block "rejected: same vendor, another model, no reason line" 0 1 "Same-Vendor-Reason is empty" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review Reviewer-Model=glm-4.6
expect_block "rejected: same vendor, another model, empty reason" 0 1 "Same-Vendor-Reason is empty" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review Reviewer-Model=glm-4.6 Same-Vendor-Reason=
expect_block "rejected: the author's own model, even with a reason" 0 1 "is the author's model" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review Reviewer-Model=zai-coding-plan/glm-5.4 \
    Same-Vendor-Reason=claimed
expect_block "rejected: Author-Model unknown" 0 1 "Author-Model is unknown" Author-Model=unknown
expect_block "counted: Author-Model human, whatever the reviewer's vendor" 1 0 "Author-Model is human" \
    Author-Model=human Reviewer-Model=no-such-prefix-model
# 同じ vendor の別 model が第二読者になれるのは、Claude Code の subagent 以外の起こし方のとき
# だけ（ADR-008）。claude-code はその subagent なので、同じ vendor の fallback は数えない。
expect_block "rejected: claude-code is a Claude Code subagent: the same-vendor fallback does not count" 0 1 \
    "claude-code is a Claude Code subagent" \
    Reviewer-Tool=claude-code Read-Only=claude-tools=Read,Grep,Glob \
    Reviewer-Model=claude-sonnet-4-5 Author-Model=claude-opus-4-1 Same-Vendor-Reason=fresh

echo "--- vendor の見分け（author / reviewer / 数えるか / 理由）---"
# 接頭辞は `/` の前を外して頭で決める。大文字小文字は区別しない。kimi-k2 の行は規則の
# 文言どおり（書き手が human で無い限り、Author・Reviewer のどちらかの vendor が unknown
# なら数えない。ADR-008）。
while read -r author reviewer counted reason; do
    [ -n "$author" ] || continue
    if [ "$counted" -eq 1 ]; then want_counted=1; want_rejected=0; verb=counted
    else want_counted=0; want_rejected=1; verb=rejected; fi
    if [ "$reason" = "-" ]; then reason=""; fi
    expect_block "$verb: author $author, reviewer $reviewer" "$want_counted" "$want_rejected" "$reason" \
        Author-Model="$author" Reviewer-Model="$reviewer"
done <<'PAIRS'
glm-5.4 gpt-5 1 -
gpt-5 zai-coding-plan/glm-5.4 1 -
claude-sonnet-4-5 gpt-5 1 -
gpt-5 o3-mini 0 Same-Vendor-Reason is empty
glm-5.4 codex-mini-latest 1 -
glm-5.4 grok-4 1 -
glm-5.4 qwen3-coder 1 -
glm-5.4 gemma-3-27b 1 -
glm-5.4 gemini-2.5-pro 1 -
GLM-5.4 gpt-5 1 -
kimi-k2 gpt-5 0 has an unknown vendor
o3-mini gpt-5 0 Same-Vendor-Reason is empty
codex-mini-latest o4-mini 0 Same-Vendor-Reason is empty
claude-opus-4-1 claude-sonnet-4-5 0 Same-Vendor-Reason is empty
grok-4 grok-3 0 Same-Vendor-Reason is empty
qwen3-coder qwen2.5-coder 0 Same-Vendor-Reason is empty
gemma-3-27b gemini-2.5-pro 0 Same-Vendor-Reason is empty
GLM-5.4 glm-5.4 0 is the author's model
glm-5.4 deepseek-v3 1 -
DeepSeek-V3 gpt-5 1 -
glm-5.4 mistral-large 0 has an unknown vendor
kimi-k2 deepseek-v3 0 has an unknown vendor
PAIRS

echo "--- model 名の中の空白と casefold ---"
# `glm-5. 4` は `GLM-5.4` と文字列として違うので、空白を許すと「別 model + 理由」で通る。
expect_block "rejected: a space in the reviewer's model name, even with a reason" 0 1 \
    "Reviewer-Model glm-5. 4 has whitespace in the model name" \
    Reviewer-Model="glm-5. 4" Author-Model=GLM-5.4 Same-Vendor-Reason=claimed
expect_block "rejected: a space in the reviewer's model name of another vendor" 0 1 \
    "Reviewer-Model gpt 5 has whitespace in the model name" Reviewer-Model="gpt 5"
expect_block "rejected: a no-break space in the author's model name" 0 1 \
    "Author-Model glm-5.${NBSP}4 has whitespace in the model name" Author-Model="glm-5.${NBSP}4"
expect_block "rejected: U+200B in the reviewer's model name" 0 1 \
    "Reviewer-Model 'glm-5.\u200b4' has a Unicode format character in the model name (U+200B)" \
    Reviewer-Model="glm-5.${ZWSP}4" Same-Vendor-Reason=claimed
# 比べるのは casefold。long s (ſ) は lower() では s に縮まないので、lower() だと別 model になる。
expect_block "rejected: the author's model spelled with a long s, even with a reason" 0 1 \
    "is the author's model" Reviewer-Model="deepſeek-v3" Author-Model=deepseek-v3 Same-Vendor-Reason=claimed

echo "--- 値の空白（Unicode の空白も空と見る）---"
expect_block "rejected: same vendor, another model, a reason of full-width spaces only" 0 1 \
    "Same-Vendor-Reason is empty" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review Reviewer-Model=glm-4.6 "Same-Vendor-Reason=${IDEO}"
expect_block "rejected: a mandatory key whose value is full-width spaces only" 0 1 \
    "empty keys: Reviewed-At" "Reviewed-At=${IDEO}"

echo "--- head・道具・形 ---"
expect_block "rejected: Reviewed-Head is another commit" 0 1 \
    "Reviewed-Head ${OTHER} != PR head ${HEAD}" Reviewed-Head=$OTHER
expect_block "rejected: Reviewed-Head is a 7-character short sha" 0 1 \
    "is not 40 lowercase hex" Reviewed-Head=abc1234
expect_block "rejected: Reviewed-Head is uppercase hex" 0 1 "is not 40 lowercase hex" Reviewed-Head=$UPPER
expect_block "rejected: Reviewer-Tool cursor" 0 1 \
    "Reviewer-Tool cursor is not one of claude-code, codex, grok, opencode" Reviewer-Tool=cursor
expect_block "rejected: Read-Only is the value of another tool" 0 1 \
    "Read-Only opencode-agent=review is not codex-sandbox=read-only, the value for codex" \
    Read-Only=opencode-agent=review
expect_block "counted: opencode with opencode-agent=review" 1 0 "" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review
expect_block "counted: grok with grok-sandbox=read-only" 1 0 "vendors differ: reviewer grok-4.7-build, xai" \
    Reviewer-Tool=grok Read-Only=grok-sandbox=read-only Reviewer-Model=grok-4.7-build
expect_block "rejected: grok with the plan-mode value" 0 1 \
    "Read-Only grok-permission=plan is not grok-sandbox=read-only, the value for grok" \
    Reviewer-Tool=grok Read-Only=grok-permission=plan Reviewer-Model=grok-4.7-build
expect_block "counted: claude-code with claude-tools=Read,Grep,Glob" 1 0 "" \
    Reviewer-Tool=claude-code Read-Only=claude-tools=Read,Grep,Glob
expect_block "rejected: a mandatory key is missing" 0 1 "missing keys: Findings" omit=Findings
expect_block "rejected: a mandatory key is empty" 0 1 "empty keys: Reviewed-At" Reviewed-At=
expect_block "rejected: another version of the shape" 0 1 "Review-Evidence v2 is not v1" Review-Evidence=v2

echo "--- Findings の値と合計 ---"
while IFS='|' read -r label value; do
    expect_block "S1: reject Findings with $label" 0 1 "$value" "Findings=$value"
done <<'FINDINGS'
free text|lots
a non-integer count|critical=two high=0 medium=0 low=0
a missing severity|critical=0 high=0 low=0
a repeated severity|critical=0 high=0 medium=0 low=0 low=1
a negative count|critical=-1 high=0 medium=0 low=0
a leading zero|critical=01 high=0 medium=0 low=0
a ten-digit count|critical=1000000000 high=0 medium=0 low=0
FINDINGS

# 3 件目は head が違うので、合計に含めない。
findings_text="$(block 'Findings=critical=3 high=0 medium=5 low=999999999')
$(block 'Findings=critical=0 high=2 medium=0 low=4')
$(block "Reviewed-Head=$OTHER" 'Findings=critical=9 high=9 medium=9 low=9')"
if focused "S1: human output shows per-block findings and the counted total"; then
    TEXT="$findings_text"
    run_tool --head "$HEAD"
    if [ "$RC" -eq 0 ] && both_out | python3 -I -c '
import re
import sys

lines = sys.stdin.read().splitlines()
counted = [line for line in lines if line.lstrip().startswith("counted:")]
other = [line for line in lines if not line.lstrip().startswith(("counted:", "rejected:"))]

def has_counts(line, counts):
    return all(re.search(r"\b%s\s*[:=]\s*%d\b" % (key, value), line)
               for key, value in zip(("critical", "high", "medium", "low"), counts))

assert any(has_counts(line, (3, 0, 5, 999999999)) for line in counted)
assert any(has_counts(line, (0, 2, 0, 4)) for line in counted)
assert any(has_counts(line, (3, 2, 5, 1000000003)) for line in other)
' 2>/dev/null; then
        ok "S1: human output shows per-block findings and the counted total"
    else
        bad "S1: human output shows per-block findings and the counted total" "rc=$RC; output: $(flat "$OUT")"
    fi
fi

echo "--- 塊の区切り ---"
expect_text "no text at all: counted=0 rejected=0, exit 3" "" 0 0
expect_text "key lines without a Review-Evidence line are not a block" "$(block | tail -n +2)" 0 0
TEXT="$(block)
$(block Reviewed-Head=$OTHER)"
expect_run "one counted and one rejected block in one text" 1 1 "!= PR head"
TEXT="$(block)
$(block Author-Model=human Reviewed-At=2026-12-06T00:01:00Z)"
expect_run "two blocks back to back, no blank line between" 2 0
TEXT="second read done.
\`\`\`
$(block)
\`\`\`"
expect_run "a block inside a code fence" 1 0
expect_text "a quoted block (every line starts with >) is not a block" "$(block | sed 's/^/> /')" 0 0
expect_text "keys may be indented" "$(block | sed 's/^/    /')" 1 0
TEXT="$(block | head -4)

$(block | tail -n +5)"
expect_run "a blank line inside ends the block" 0 1 \
    "missing keys: Reviewed-Head, Reviewed-At, Read-Only, Findings"
TEXT="$(block)
Reviewer-Model: gpt-5"
expect_run "a repeated key rejects the block" 0 1 "repeated keys: Reviewer-Model"
TEXT="$(block | head -3)
Note: inserted here
$(block | tail -n +4)"
expect_run "a line with another key ends the block" 0 1 \
    "missing keys: Author-Model, Reviewed-Head, Reviewed-At, Read-Only, Findings"
TEXT="$(block)
That is all."
expect_run "prose right after the block does not spoil it" 1 0
expect_text "CRLF line endings" "$(block | sed $'s/$/\r/')" 1 0
TEXT='Review-Evidence: v1
Reviewer-Tool: codex | opencode | claude-code
Reviewer-Model: <model>
Author-Model: <model | human | unknown>
Reviewed-Head: <40-character sha>
Reviewed-At: <ISO 8601>
Read-Only: <codex-sandbox=read-only | opencode-agent=review | claude-tools=Read,Grep,Glob>
Findings: critical=<n> high=<n> medium=<n> low=<n>
Same-Vendor-Reason: <any>'
expect_run "a pasted template with placeholders is not evidence" 0 1 "is not 40 lowercase hex"
LONG=$(printf 'x%.0s' {1..80})
expect_text "a long value is cut in the reason" "$(block Reviewer-Tool="$LONG")" 0 1 "${LONG:0:60}..."

# LF は出力の区切り。観測値の C0・DEL・C1 は実バイトで出てはいけない。
control_chars=$'\001\033\177\302\233'
no_raw_controls() {
    python3 -I -c '
import sys

text = sys.stdin.buffer.read().decode("utf-8")
sys.exit(any(c != "\n" and (ord(c) < 32 or 127 <= ord(c) <= 159) for c in text))
'
}
if focused "S5(ii): helper escapes or removes C0, ESC, DEL and C1 in observed values"; then
    TEXT="$(block "Reviewer-Tool=before${control_chars}after")"
    run_tool --head "$HEAD"
    if [ "$RC" -eq 3 ] && both_out | grep -qF 'rejected: Reviewer-Tool before' \
        && both_out | grep -qF 'after' && both_out | no_raw_controls; then
        ok "S5(ii): helper escapes or removes C0, ESC, DEL and C1 in observed values"
    else
        bad "S5(ii): helper escapes or removes C0, ESC, DEL and C1 in observed values" \
            "rc=$RC; expected a rejection naming before/after without raw controls"
    fi
fi

echo "--- exit code と引数 ---"
TEXT="$(block)"
expect_rc "--head that is not 40 hex: exit 2, names the value" 2 \
    "review-evidence error: --head must be 40 lowercase hex characters, got abc1234" --head abc1234
expect_rc "--head in uppercase: exit 2" 2 "" --head "$UPPER"
expect_rc "no --head: exit 2" 2 ""
expect_rc "--help: exit 0 and shows --head" 0 "--head SHA" --head "$HEAD" --help
TEXT=""
expect_result "nothing to read: counted=0 rejected=0, exit 3" 0 0 "" --head "$HEAD"

echo "--- helper の件数行 ---"
TEXT="$(block)"
expect_line "the helper's count line has no incomplete marker" 0 \
    "review-evidence counted=1 rejected=0" --head "$HEAD"
expect_absent "the helper prints no incomplete marker anywhere" 0 "incomplete" --head "$HEAD"

echo "--- --evidence ---"
# 1 投稿 = JSON 配列の 1 要素。SHA-256 は本文に含まれない行や末尾の改行も含む全バイトから取る。
bodies_json() { python3 -I -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "$@"; }
file_sha256() {
    python3 -I -c 'import hashlib, sys; from pathlib import Path; print(hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest())' "$1"
}
printf '%s\n' "$(block)" >"$SB/one.txt"
printf '%s\n' "$(block Author-Model=human Reviewed-At=2026-12-06T00:01:00Z)" >"$SB/two.txt"
bodies_json "Review-Evidence-Id: $(file_sha256 "$SB/one.txt")" \
    "Review-Evidence-Id: $(file_sha256 "$SB/two.txt")" >"$SB/file-ids.json"
TEXT=""
expect_result "--evidence FILE is read when stdin is empty, and named in the line" 1 0 "[$SB/one.txt:1]" \
    --head "$HEAD" --bodies-json "$SB/file-ids.json" --evidence "$SB/one.txt"
TEXT="$(block)"
expect_result "stdin and --evidence FILE are read together" 2 0 "[$SB/two.txt:1]" \
    --head "$HEAD" --bodies-json "$SB/file-ids.json" --evidence "$SB/two.txt"
TEXT=""
expect_result "--evidence twice" 2 0 "" \
    --head "$HEAD" --bodies-json "$SB/file-ids.json" --evidence "$SB/one.txt" --evidence "$SB/two.txt"
expect_rc "--evidence FILE that cannot be read: exit 2, names the path" 2 \
    "cannot read --evidence $SB/missing.txt" --head "$HEAD" --evidence "$SB/missing.txt"
if focused "a closed stdin is empty; the file still counts"; then
    OUT=$(python3 -I "$TOOL" --head "$HEAD" --bodies-json "$SB/file-ids.json" --evidence "$SB/one.txt" 0<&- 2>&1); RC=$?
    ERR=""
    assert_rc "a closed stdin is empty; the file still counts" 0 "review-evidence counted=1 rejected=0"
fi
printf '%s\n' "$(block | head -4)" >"$SB/first.txt"
printf '%s\n' "$(block | tail -n +5)" >"$SB/second.txt"
bodies_json "Review-Evidence-Id: $(file_sha256 "$SB/first.txt")" \
    "Review-Evidence-Id: $(file_sha256 "$SB/second.txt")" >"$SB/half-ids.json"
TEXT=""
expect_result "two --evidence files, each with half of the block: counted=0 (a file is one comment)" 0 1 \
    "missing keys: Reviewed-Head, Reviewed-At, Read-Only, Findings" \
    --head "$HEAD" --bodies-json "$SB/half-ids.json" --evidence "$SB/first.txt" --evidence "$SB/second.txt"
# --evidence の file は普通の file で、1 MiB まで。
expect_rc "--evidence /dev/null: exit 2, it is not a regular file" 2 \
    "--evidence /dev/null is not a regular file" --head "$HEAD" --evidence /dev/null
expect_rc "--evidence DIR: exit 2, it is not a regular file" 2 \
    "--evidence $SB is not a regular file" --head "$HEAD" --evidence "$SB"
if mkfifo "$SB/fifo" 2>/dev/null; then
    # 書き手を 1 つ付ける。読む版（直す前）はここで 1 行を受け取って EOF まで進む。読まない版の
    # ときは書き手が open で待ち続けるので、走らせた後で止める。
    ( printf 'Review-Evidence: v1\n' >"$SB/fifo" ) &
    FIFO_WRITER=$!
    expect_rc "--evidence FIFO: not opened, exit 2, names the path" 2 \
        "--evidence $SB/fifo is not a regular file" --head "$HEAD" --evidence "$SB/fifo"
    kill "$FIFO_WRITER" 2>/dev/null
    wait "$FIFO_WRITER" 2>/dev/null
else
    skip "mkfifo failed: a --evidence FIFO was not tried"
fi
block_bytes=$(printf '%s' "$(block)" | wc -c | tr -d ' ')
{ printf '%s\n' "$(block)"
  printf 'Note: %s\n' "$(head -c $((1048576 - block_bytes - 8)) /dev/zero | tr '\0' x)"; } >"$SB/limit.txt"
if [ "$(wc -c <"$SB/limit.txt" | tr -d ' ')" -eq 1048576 ]; then
    TEXT=""
    bodies_json "Review-Evidence-Id: $(file_sha256 "$SB/limit.txt")" >"$SB/limit-id.json"
    expect_result "a --evidence file of exactly 1 MiB is read" 1 0 "" \
        --head "$HEAD" --bodies-json "$SB/limit-id.json" --evidence "$SB/limit.txt"
else
    bad "a --evidence file of exactly 1 MiB is read" \
        "the test file is $(wc -c <"$SB/limit.txt" | tr -d ' ') bytes, not 1048576"
fi
printf 'x' >>"$SB/limit.txt"
TEXT=""
expect_rc "a --evidence file over 1 MiB is not read: exit 2, names the path and the size" 2 \
    "--evidence $SB/limit.txt is larger than 1 MiB (1048577 bytes)" \
    --head "$HEAD" --evidence "$SB/limit.txt"

if [ "$HAVE_JQ" -eq 1 ]; then
    echo "--- --bodies-json（投稿ごとに渡す）---"
    bodies_json "$(block | head -4)" "$(block | tail -n +5)" >"$SB/split.json"
    TEXT=""
    expect_result "two comments, each with half of the block: counted=0, no block spans comments" 0 1 \
        "missing keys: Reviewed-Head, Reviewed-At, Read-Only, Findings" \
        --head "$HEAD" --bodies-json "$SB/split.json"
    if focused "the half block is named by its comment: path[index]:line"; then
        run_tool --head "$HEAD" --bodies-json "$SB/split.json"
        assert_rc "the half block is named by its comment: path[index]:line" 3 "[$SB/split.json[0]:1]"
    fi
    bodies_json "no block here" "$(block)" "$(block Author-Model=human Reviewed-At=2026-12-06T00:01:00Z)" >"$SB/three.json"
    TEXT=""
    expect_result "a whole block in a comment counts, once per comment" 2 0 "[$SB/three.json[2]:1]" \
        --head "$HEAD" --bodies-json "$SB/three.json"
    TEXT="$(block Reviewed-At=2026-12-06T00:02:00Z)"
    expect_result "stdin is one more comment next to the array" 3 0 "" \
        --head "$HEAD" --bodies-json "$SB/three.json"
    bodies_json >"$SB/empty.json"
    TEXT=""
    expect_result "an empty array holds no comment" 0 0 "" --head "$HEAD" --bodies-json "$SB/empty.json"
    printf 'not json' >"$SB/notjson.json"
    expect_rc "--bodies-json that is not JSON: exit 2, names the path" 2 \
        "--bodies-json $SB/notjson.json is not JSON" --head "$HEAD" --bodies-json "$SB/notjson.json"
    printf '{"body": "x"}' >"$SB/object.json"
    expect_rc "--bodies-json that is not an array: exit 2" 2 \
        "--bodies-json $SB/object.json is not a JSON array" --head "$HEAD" --bodies-json "$SB/object.json"
    printf '[1]' >"$SB/number.json"
    expect_rc "--bodies-json whose element is not a string: exit 2, names the element" 2 \
        "--bodies-json $SB/number.json: element 0 is not a string" --head "$HEAD" --bodies-json "$SB/number.json"

    at_bodies_limit="--bodies-json at 16 MiB: the valid comment counts"
    over_bodies_limit="--bodies-json over 16 MiB: refused with exit 2"
    if focused "$at_bodies_limit" || focused "$over_bodies_limit"; then
        bodies_limit_file="$SB/bodies-limit.json"
        if python3 -I - "$SB/one.txt" "$bodies_limit_file" <<'PY'
import json
import sys
from pathlib import Path

block = Path(sys.argv[1]).read_text(encoding="utf-8")
empty = json.dumps(["", block])
other = "x" * ((16 << 20) - len(empty))
Path(sys.argv[2]).write_bytes(json.dumps([other, block]).encode("ascii"))
PY
        then
            expect_result "$at_bodies_limit" 1 0 "[${bodies_limit_file}[1]:1]" \
                --head "$HEAD" --bodies-json "$bodies_limit_file"
            # JSON の形を保ったまま上限を 1 byte 超える。
            printf '\n' >>"$bodies_limit_file"
            expect_rc "$over_bodies_limit" 2 \
                "review-evidence: refused $bodies_limit_file: --bodies-json $bodies_limit_file is larger than 16 MiB (16777217 bytes)" \
                --head "$HEAD" --bodies-json "$bodies_limit_file"
        else
            bad "could not prepare the --bodies-json size checks" "$bodies_limit_file"
        fi
    fi

    # one_json — OUT 全体が JSON の文書 1 つだけのとき 0。前に余計な行があったり、文書が 2 つ
    # 並んでいたりしても落ちる（`jq -e` 単独は文書を順に読み、最後の文書だけで通る）。
    one_json() { printf '%s' "$OUT" | python3 -I -c 'import json, sys; json.load(sys.stdin)' >/dev/null 2>&1; }
    # want_json <name> <rc> <jq filter> — 直近の実行の OUT が JSON の文書 1 つだけでもある事を見る。
    want_json() {
        focused "$1" || return 0
        if [ "$RC" -eq "$2" ] && one_json && printf '%s' "$OUT" | jq -e "$3" >/dev/null 2>&1; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); output: $(flat "$OUT")"
        fi
    }
    # expect_json <name> <rc> <jq filter> [tool args...]
    expect_json() {
        local name="$1" want_rc="$2" filter="$3"
        shift 3
        focused "$name" || return 0
        run_tool "$@"
        want_json "$name" "$want_rc" "$filter"
    }

    echo "--- --json ---"
    TEXT="$(block)"
    expect_json "--json: the same result as one JSON object" 0 \
        '.counted == 1 and .rejected == 0 and (.blocks | length) == 1
         and .blocks[0].decision == "counted" and .blocks[0].source == "stdin" and .blocks[0].line == 1
         and .blocks[0].reviewer_tool == "codex" and .blocks[0].reviewer_model == "gpt-5"
         and .blocks[0].author_model == "glm-5.4" and .blocks[0].reviewed_head == "'"$HEAD"'"
         and .blocks[0].read_only == "codex-sandbox=read-only"' --head "$HEAD" --json
    if focused "helper --json: a successful result has no incomplete field"; then
        run_tool --head "$HEAD" --json
        want_json "helper --json: a successful result has no incomplete field" 0 \
            '.counted == 1 and (has("incomplete") | not)'
        assert_err "--json on success: nothing on stderr" 0 ""
    fi
    if focused "helper --json: a bad --head is one error object on stdout"; then
        run_tool --head abc1234 --json
        want_json "helper --json: a bad --head is one error object on stdout" 2 \
            '.error == "--head must be 40 lowercase hex characters, got abc1234"
             and .counted == null and .rejected == null and .blocks == [] and (has("incomplete") | not)'
        assert_err "helper --json: a bad --head has no duplicate diagnostic on stderr" 2 ""
    fi
    TEXT="$(block)"
    expect_json "--json: an unreadable --evidence FILE is rejected alongside counted stdin" 2 \
        '.error == "cannot read --evidence '"$SB"'/missing.txt: No such file or directory"
         and .counted == 1 and .rejected == 1 and .incomplete == true and (.blocks | length) == 2
         and any(.blocks[]; .source == "stdin" and .decision == "counted")
         and any(.blocks[]; .source == "'"$SB"'/missing.txt" and .decision == "rejected"
             and .line == null and (.reason | contains("'"$SB"'/missing.txt: No such file or directory")))' \
        --head "$HEAD" --json --evidence "$SB/missing.txt"
    expect_json "--json: an unreadable --bodies-json FILE still stops evaluation" 2 \
        '.error == "cannot read --bodies-json '"$SB"'/missing.json: No such file or directory"
         and .counted == null and .rejected == null and .blocks == [] and (has("incomplete") | not)' \
        --head "$HEAD" --json --bodies-json "$SB/missing.json"

    TEXT="$findings_text"
    expect_json "S1: JSON includes numeric findings per counted block and a counted-only total" 0 \
        '.counted == 2 and .rejected == 1
         and ([.blocks[] | select(.decision == "counted") | .findings] | sort_by(.critical))
             == [{"critical":0,"high":2,"medium":0,"low":4},{"critical":3,"high":0,"medium":5,"low":999999999}]
         and .findings_total == {"critical":3,"high":2,"medium":5,"low":1000000003}' --head "$HEAD" --json

    echo "--- PR の投稿に在るファイルの ID ---"
    printf '%s\n\nNote: trailing bytes\n' "$(block)" >"$SB/linked.txt"
    linked_sha=$(file_sha256 "$SB/linked.txt")
    bodies_json "unrelated post" "See the attached review.
Review-Evidence-Id: $linked_sha" >"$SB/linked.json"
    TEXT=""
    expect_result "S4: the matching full-file SHA-256 in a PR post counts" 1 0 "[$SB/linked.txt:1]" \
        --head "$HEAD" --bodies-json "$SB/linked.json" --evidence "$SB/linked.txt"
    expect_json "S4: a standalone file is rejected because there are no PR posts" 3 \
        '.counted == 0 and .rejected == 1
         and (.blocks[0].reason | test("PR|--bodies-json"; "i")
              and test("no |missing|absent|not |without|requires?|needs?|無"; "i"))' \
        --head "$HEAD" --evidence "$SB/linked.txt" --json

    unlinked_reason='.counted == 0 and .rejected == 1 and .blocks[0].decision == "rejected"
        and (.blocks[0].reason | contains("'"$linked_sha"'") and test("PR"; "i") and test("id"; "i")
             and test("no |missing|absent|not |without|lacks|無"; "i"))'
    bodies_json "unrelated post" >"$SB/unrelated.json"
    TEXT="Review-Evidence-Id: $linked_sha"
    expect_json "S4: an ID on stdin cannot replace an ID in the PR posts" 3 "$unlinked_reason" \
        --head "$HEAD" --bodies-json "$SB/unrelated.json" --evidence "$SB/linked.txt" --json
    TEXT=""
    bodies_json "quoted inline: Review-Evidence-Id: $linked_sha" \
        "Review-Evidence-Id: $(printf '%s' "$linked_sha" | tr 'a-f' 'A-F')" >"$SB/wrong-id-format.json"
    expect_json "S4: inline or uppercase IDs do not link a file" 3 "$unlinked_reason" \
        --head "$HEAD" --bodies-json "$SB/wrong-id-format.json" --evidence "$SB/linked.txt" --json
    expect_json "S4: the SHA-256 of only the block does not link the full file" 3 "$unlinked_reason" \
        --head "$HEAD" --bodies-json "$SB/file-ids.json" --evidence "$SB/linked.txt" --json

    echo "--- 同じ読みを一度だけ数える ---"
    bodies_json "$(block Author-Model=human)" "$(block)" >"$SB/repeated.json"
    expect_json "S5(i): repeated PR posts count once even when Author-Model differs" 0 '.counted == 1' \
        --head "$HEAD" --bodies-json "$SB/repeated.json" --json
    bodies_json "$(block)" "Review-Evidence-Id: $linked_sha" >"$SB/repeated-linked.json"
    expect_json "S5(i): the same reading in a PR post and a linked file counts once" 0 '.counted == 1' \
        --head "$HEAD" --bodies-json "$SB/repeated-linked.json" --evidence "$SB/linked.txt" --json

    # JSON 配列の source も人向け出力に使う観測値。
    jq -n --arg source "before${control_chars}after" --arg body "$(block)" \
        '[{source: $source, body: $body}]' >"$SB/control-source.json"
    if focused "S5(ii): helper escapes or removes controls in a source label"; then
        run_tool --head "$HEAD" --bodies-json "$SB/control-source.json"
        if [ "$RC" -eq 0 ] && both_out | grep -qF '[before' \
            && both_out | grep -qF 'after:1]' && both_out | no_raw_controls; then
            ok "S5(ii): helper escapes or removes controls in a source label"
        else
            bad "S5(ii): helper escapes or removes controls in a source label" \
                "rc=$RC; expected a counted block naming before/after without raw controls"
        fi
    fi
    # 検査自身の確かめ: 文書が 2 つ並んだ stdout は通さない。
    if focused "the --json check refuses a second document, which jq -e alone lets through"; then
        OUT='{"review_evidence": {"counted": 0}} {"review_evidence": {"counted": 1}}'
        RC=0
        if printf '%s' "$OUT" | jq -e '.review_evidence.counted == 1' >/dev/null 2>&1 && ! one_json; then
            ok "the --json check refuses a second document, which jq -e alone lets through"
        else
            bad "the --json check refuses a second document, which jq -e alone lets through" \
                "jq -e alone did not let it through, or one_json let it through; output: $(flat "$OUT")"
        fi
    fi
else
    skip "jq not found: --bodies-json and the --json output of review_evidence.py were not checked"
fi

# mutate <source> <destination> <exact text> <replacement>
# 置換が 1 箇所でも起きたときだけ 0 を返す。
mutate() {
    FROM="$3" TO="$4" awk '
        BEGIN { n = 0 }
        {
            while ((i = index($0, ENVIRON["FROM"])) > 0) {
                $0 = substr($0, 1, i - 1) ENVIRON["TO"] substr($0, i + length(ENVIRON["FROM"]))
                n++
            }
            print
        }
        END { exit(n > 0 ? 0 : 3) }
    ' "$1" >"$2"
}

# ---------------------------------------------------------------------------------------------
echo ""
echo "=== b. check-pr-reviews.sh Source 4（結合）==="
if [ -n "${IN_MUTANT:-}" ]; then
    : # a mutant run (節 d) repeats section a only
elif [ "$HAVE_JQ" -eq 0 ]; then
    skip "jq not found: the fake gh cannot evaluate --jq; the integration checks did not run"
else
    # die <message> <detail> — 偽物の gh が使えない。実の gh に届かないように、何も走らせずに終わる。
    die() {
        bad "$1" "$2"
        echo "---"
        echo "pass=$PASS fail=$FAIL skip=$SKIP"
        exit 1
    }
    mkdir -p "$SB/bin" || die "the directory for the fake gh could not be created" "$SB/bin"
    # fake gh — canned answers only. Every --jq expression is evaluated by the real jq on each
    # page, so the script under test sees what the real gh prints for the same expression. It reads:
    #   gh repo view --json nameWithOwner -q .nameWithOwner
    #   gh pr view <pr> --json headRefOid|updatedAt -q .<field>
    #   gh api repos/<repo>/<endpoint> [--paginate] --jq <expression>
    # Every list has two pages. The second is printed only with --paginate, as with gh.
    #   FAKE_HEAD_SHA, FAKE_PUSH_TIME, FAKE_BEFORE
    #   FAKE_BLOCK_FILE, FAKE_BAD_BLOCK_FILE — JSON files that hold one string each (a block)
    #   FAKE_BLOCK_WHERE (none|reviews|inline|issue)  FAKE_BLOCK_PAGE (1|2)
    #   FAKE_SPLIT_BLOCK=1 — the block's first four lines end a comment in FAKE_BLOCK_WHERE
    #     and the rest starts the first comment of the next list (reviews, inline, issue)
    #   FAKE_WITH_BAD_BLOCK=1  FAKE_BOT_MUST_FIX=1
#   FAKE_EVIDENCE_IDS — ID の行を含む追加の PR 投稿
    #   FAKE_BOT_BODY=block|mustfix-block — the claude[bot] review body holds the block
    #   FAKE_BOT_ISSUE_BODY=block|summary — an old claude[bot] issue comment with a block or a neutral summary
    #   FAKE_FAIL="reviews inline issue" — the paginated lists that fail; FAKE_FAIL_RC (3 when unset)
    cat >"$SB/bin/gh" <<'EOF' || die "the fake gh could not be written" "$SB/bin/gh"
#!/usr/bin/env bash
if [ "${1:-}" = repo ] && [ "${2:-}" = view ]; then
    printf '%s\n' "${FAKE_REPO:-owner/repo}"
    exit 0
fi
if [ "${1:-}" = pr ] && [ "${2:-}" = view ]; then
    case "$*" in
        *headRefOid*) printf '%s\n' "$FAKE_HEAD_SHA" ;;
        *updatedAt*) printf '%s\n' "$FAKE_PUSH_TIME" ;;
        *) echo "fake gh: unexpected gh pr view: $*" >&2; exit 1 ;;
    esac
    exit 0
fi
if [ "${1:-}" != api ]; then
    echo "fake gh: unexpected command: $*" >&2
    exit 1
fi
endpoint="$2"
shift 2
paginate=false
expression=""
while [ $# -gt 0 ]; do
    case "$1" in
        --paginate) paginate=true ;;
        --jq) expression="$2"; shift ;;
        *) echo "fake gh: unexpected argument: $1" >&2; exit 1 ;;
    esac
    shift
done
repo="${FAKE_REPO:-owner/repo}"
case "$endpoint" in
    "repos/$repo/pulls/"*"/reviews") kind=reviews; next=inline ;;
    "repos/$repo/pulls/"*"/comments") kind=inline; next=issue ;;
    "repos/$repo/issues/"*"/comments") kind=issue; next=none ;;
    *) echo "fake gh: unexpected endpoint: $endpoint" >&2; exit 1 ;;
esac
if $paginate; then
    case " ${FAKE_FAIL:-} " in
        *" $kind "*) echo "gh: fake failure for ${endpoint}" >&2; exit "${FAKE_FAIL_RC:-3}" ;;
    esac
fi
pages=$(jq -n -c \
    --arg kind "$kind" --arg next "$next" --arg where "${FAKE_BLOCK_WHERE:-none}" \
    --arg page "${FAKE_BLOCK_PAGE:-1}" --arg split "${FAKE_SPLIT_BLOCK:-0}" \
    --arg bad "${FAKE_WITH_BAD_BLOCK:-0}" --arg mustfix "${FAKE_BOT_MUST_FIX:-0}" \
    --arg ids "${FAKE_EVIDENCE_IDS:-}" \
    --arg botbody "${FAKE_BOT_BODY:-}" --arg botissue "${FAKE_BOT_ISSUE_BODY:-}" \
    --arg sha "$FAKE_HEAD_SHA" --arg before "$FAKE_BEFORE" \
    --slurpfile block "$FAKE_BLOCK_FILE" --slurpfile other "$FAKE_BAD_BLOCK_FILE" '
    def someone(body): {user: {login: "someone"}, body: body, submitted_at: $before, created_at: $before, commit_id: $sha};
    def bot(body): {user: {login: "claude[bot]"}, body: body, submitted_at: $before, created_at: $before, commit_id: $sha};
    def blines: ($block[0] | split("\n"));
    def here($n): ($kind == $where and ($page | tonumber) == $n);
    def review_body: (if $botbody == "block" then "second read done\n\n" + $block[0]
                      elif $botbody == "mustfix-block" then "MUST FIX: the thing\n\n" + $block[0]
                      else "" end);
    def page($n):
        (if $kind == "reviews" and $n == 1 then [bot(review_body)] else [] end)
        + (if $kind == "issue" and $n == 1 then
            if $botissue == "block" then [bot("second read done\n\n" + $block[0])]
            elif $botissue == "summary" then [bot("Review complete.")]
            else [] end
          else [] end)
        + (if here($n) and $split != "1" then [someone("second read done\n\n" + $block[0])] else [] end)
        + (if here($n) and $split == "1"
            then [someone("second read done\n\n" + (blines[:4] | join("\n")))] else [] end)
        + (if $split == "1" and $n == 1 and $kind == $next
            then [someone(blines[4:] | join("\n"))] else [] end)
        + (if $bad == "1" and $kind == "issue" and $n == 1 then [someone($other[0])] else [] end)
        + (if $ids != "" and $kind == "issue" and $n == 1 then [someone($ids)] else [] end)
        + (if $mustfix == "1" and $kind == "issue" and $n == 1 then [bot("MUST FIX: the thing")] else [] end);
    [page(1), page(2)]') || exit 1
page=0
while [ "$page" -lt 2 ]; do
    if ! $paginate && [ "$page" -gt 0 ]; then
        break
    fi
    printf '%s' "$pages" | jq -c ".[$page]" | jq -r "$expression" || exit $?
    page=$((page + 1))
done
EOF
    [ -s "$SB/bin/gh" ] || die "the fake gh is empty" "$SB/bin/gh"
    chmod +x "$SB/bin/gh" || die "the fake gh could not be made executable" "$SB/bin/gh"
    # PATH の先頭を偽物の dir にして、`command -v gh` が偽物を指す事を確かめてから流す。
    PATH="$SB/bin:$PATH"
    export PATH
    [ "$(command -v gh)" = "$SB/bin/gh" ] \
        || die "the gh on PATH is not the fake" "command -v gh says: $(command -v gh)"
    ok "the fake gh is the gh on PATH"

    FAKE_HEAD_SHA=2222222222222222222222222222222222222222
    FAKE_PUSH_TIME="2026-12-06T12:00:00Z"
    FAKE_BEFORE="2026-12-06T10:00:00Z"
    # a block a second reader posts: an opencode review of a commit another vendor's model wrote
    FAKE_BLOCK="Review-Evidence: v1
Reviewer-Tool: opencode
Reviewer-Model: zai-coding-plan/glm-4.6
Author-Model: claude-sonnet-4-5
Reviewed-Head: ${FAKE_HEAD_SHA}
Reviewed-At: 2026-12-06T10:00:00Z
Read-Only: opencode-agent=review
Findings: critical=0 high=0 medium=0 low=0"
    # block_file <name> <text> — $SB/<name>.json holds the text as one JSON string. The fake gh
    # reads it with --slurpfile, so a block of any size reaches it without a command line.
    block_file() { printf '%s' "$2" | jq -Rs '.' >"$SB/$1.json"; }
    block_file block "$FAKE_BLOCK"
    block_file bad-block "${FAKE_BLOCK/Reviewed-Head: $FAKE_HEAD_SHA/Reviewed-Head: $OTHER}"
    export FAKE_BLOCK_FILE="$SB/block.json" FAKE_BAD_BLOCK_FILE="$SB/bad-block.json"
    FAKE_BLOCK_WHERE=none
    FAKE_BLOCK_PAGE=1
    FAKE_SPLIT_BLOCK=0
    FAKE_WITH_BAD_BLOCK=0
    FAKE_BOT_MUST_FIX=0
    FAKE_EVIDENCE_IDS=""
    FAKE_BOT_BODY=""
    FAKE_BOT_ISSUE_BODY=""
    FAKE_FAIL=""
    export FAKE_HEAD_SHA FAKE_PUSH_TIME FAKE_BEFORE
    export FAKE_BLOCK_WHERE FAKE_BLOCK_PAGE FAKE_SPLIT_BLOCK FAKE_WITH_BAD_BLOCK FAKE_BOT_MUST_FIX
    export FAKE_BOT_BODY FAKE_BOT_ISSUE_BODY FAKE_FAIL FAKE_EVIDENCE_IDS
    CHECK_PATH="" # set to a PATH to run under (the no-python3 check); empty means the test's own PATH

    # run_check [args...] — $UNDER_TEST を偽物の gh に差し替えて走らせる。
    # OUT (stdout), ERR (stderr), RC を残す。
    run_check() {
        local rc=0
        OUT=$(PATH="${CHECK_PATH:-$PATH}" "$SH" "$UNDER_TEST" "$@" 2>"$SB/stderr") || rc=$?
        ERR=$(cat "$SB/stderr")
        RC=$rc
    }
    # want <name> <rc> <substring of stdout>  /  want_not: the substring must be absent
    want() {
        if [ "$RC" -eq "$2" ] && grep -qF -- "$3" <<<"$OUT"; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stdout should contain: $3; stdout: $(flat "$OUT")"
        fi
    }
    want_not() {
        if [ "$RC" -eq "$2" ] && ! grep -qF -- "$3" <<<"$OUT"; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stdout should not contain: $3; stdout: $(flat "$OUT")"
        fi
    }
    # want_line <name> <rc> <exact line of stdout>
    want_line() {
        if [ "$RC" -eq "$2" ] && grep -qxF -- "$3" <<<"$OUT"; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stdout should have the line: $3; stdout: $(flat "$OUT")"
        fi
    }
    # want_last <name> <rc> <substring of the final stdout line>
    want_last() {
        local line="${OUT##*$'\n'}"
        if [ "$RC" -eq "$2" ] && [[ "$line" == *"$3"* ]]; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); final line should contain: $3; final line: $line"
        fi
    }
    # want_err <name> <rc> <substring of stderr>
    want_err() {
        if [ "$RC" -eq "$2" ] && grep -qF -- "$3" <<<"$ERR"; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stderr should contain: $3; stderr: $(flat "$ERR")"
        fi
    }
    # want_err_not <name> <rc> <text that must be absent from stderr>
    want_err_not() {
        if [ "$RC" -eq "$2" ] && ! grep -qF -- "$3" <<<"$ERR"; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stderr should not contain: $3; stderr: $(flat "$ERR")"
        fi
    }
    # want_err_count <name> <rc> <count> <extended regex> — stderr に合う行がちょうど count 行
    want_err_count() {
        local count
        count=$(grep -cE -- "$4" <<<"$ERR")
        if [ "$RC" -eq "$2" ] && [ "$count" -eq "$3" ]; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2), matching lines=${count} (want $3); stderr: $(flat "$ERR")"
        fi
    }

    echo "--- 三箇所の本文を、投稿者を問わず読む ---"
    # Build an unrelated post on disk. The fake gh reads it with --slurpfile.
    jq -n '"x" * (2 * 1024 * 1024)' >"$SB/large-comment.json" \
        || die "the large fake comment could not be written" "$SB/large-comment.json"
    run_large_bodies_check() {
        FAKE_BLOCK_WHERE=reviews FAKE_WITH_BAD_BLOCK=1 FAKE_BAD_BLOCK_FILE="$SB/large-comment.json" \
            run_check 123 --json
    }
    run_large_bodies_check
    want_json "a 2 MiB unrelated comment and a valid block: counted=1, complete" 0 \
        '.review_evidence.counted == 1 and .review_evidence.rejected == 0
         and .review_evidence.incomplete == false
         and (.review_evidence.blocks | length) == 1 and .review_evidence.blocks[0].decision == "counted"'

    FAKE_BLOCK_WHERE=reviews
    run_check 123
    want "a block in a review by someone: counted=1, exit 0" 0 "review-evidence counted=1 rejected=0"
    want_line "a success: the count line has no incomplete" 0 "  review-evidence counted=1 rejected=0"
    want "the per-block line shows its reason" 0 \
        "counted: vendors differ: reviewer zai-coding-plan/glm-4.6, zhipu, author claude-sonnet-4-5, anthropic"
    want "Sources 1-3 still read claude[bot] only" 0 "Found 0 review(s) with body text"
    want "the head is still shown with 7 characters" 0 "Latest commit: 2222222"
    FAKE_BLOCK_WHERE=inline
    run_check 123
    want "a block in an inline comment: counted=1" 0 "review-evidence counted=1 rejected=0"
    FAKE_BLOCK_WHERE=issue
    run_check 123
    want "a block in an issue comment: counted=1" 0 "review-evidence counted=1 rejected=0"
    FAKE_BLOCK_WHERE=none
    run_check 123
    want "no block anywhere: counted=0 and the usual exit 0" 0 "review-evidence counted=0 rejected=0"
    want_line "no block: the count line has no incomplete either" 0 "  review-evidence counted=0 rejected=0"
    want "no block: the verdict line is unchanged" 0 "✅ No blocking issues found."
    want_last "S3: the final line says no second-reader evidence was counted" 0 "No second-reader evidence counted"
    run_check 123 --require-evidence
    want_last "S3: --require-evidence exits 3 when no evidence was counted" 3 "No second-reader evidence counted"
    FAKE_BOT_MUST_FIX=1
    run_check 123 --require-evidence
    want "S3: a legacy MUST FIX takes precedence over --require-evidence" 1 "❌ MUST FIX items remain."
    run_check 123 --latest-only --require-evidence
    want "S3: a stale review takes precedence over --require-evidence" 2 "Review still pending"
    FAKE_BOT_MUST_FIX=0
    FAKE_BLOCK_WHERE=reviews
    FAKE_WITH_BAD_BLOCK=1
    run_check 123
    want "a block with another head is rejected next to a counted one" 0 "review-evidence counted=1 rejected=1"
    want "the rejected line carries both heads" 0 "Reviewed-Head ${OTHER} != PR head ${FAKE_HEAD_SHA}"
    FAKE_WITH_BAD_BLOCK=0

    echo "--- 投稿をまたいで塊を作らない ---"
    FAKE_SPLIT_BLOCK=1
    run_check 123
    want "the two halves of a block in two comments are not one counted block" 0 \
        "review-evidence counted=0 rejected=1"
    want "the half that starts a block is rejected where its comment ends" 0 \
        "missing keys: Reviewed-Head, Reviewed-At, Read-Only, Findings"
    want "the rejected half is named by its comment" 0 "bodies.json[1]:3]"
    run_check 123 --json
    want_json "--json: the two halves give one rejected block and nothing counted" 0 \
        '.review_evidence.counted == 0 and .review_evidence.rejected == 1
         and (.review_evidence.blocks | length) == 1 and .review_evidence.incomplete == false'
    FAKE_SPLIT_BLOCK=0
    FAKE_BLOCK_WHERE=none

    echo "--- --evidence をそのまま渡す ---"
    printf '%s\n' "$FAKE_BLOCK" >"$SB/evidence.txt"
    printf '%s\n' "${FAKE_BLOCK/2026-12-06T10:00:00Z/2026-12-06T10:01:00Z}" >"$SB/evidence-two.txt"
    evidence_sha=$(file_sha256 "$SB/evidence.txt")
    FAKE_EVIDENCE_IDS="Review-Evidence-Id: $evidence_sha
Review-Evidence-Id: $(file_sha256 "$SB/evidence-two.txt")"
    run_check 123 --evidence "$SB/evidence.txt"
    want "--evidence FILE: counted=1, the file is named" 0 "[$SB/evidence.txt:1]"
    run_check 123 --evidence "$SB/evidence.txt" --evidence "$SB/evidence-two.txt"
    want "--evidence twice: counted=2" 0 "review-evidence counted=2 rejected=0"
    run_check 123 --json --evidence "$SB/evidence.txt" --evidence "$SB/evidence.txt"
    want_json "S5(i): passing the same linked file twice counts once" 0 '.review_evidence.counted == 1'
    FAKE_EVIDENCE_IDS=""
    run_check 123 --evidence "$SB/evidence.txt"
    want "S4: the script rejects a file without an ID in the PR posts" 0 "review-evidence counted=0 rejected=1"
    run_check 123 --evidence "$SB/missing.txt"
    want_err "an unreadable --evidence FILE is an input error (exit 2) and names the path" 2 \
        "review-evidence: cannot read --evidence $SB/missing.txt"
    want "an unreadable --evidence FILE: Source 4 is incomplete, with one rejection" 2 \
        "review-evidence counted=0 rejected=1 incomplete=1"
    want_err_count "an unreadable --evidence FILE: exactly one review-evidence line on stderr" 2 1 '^review-evidence'

    FAKE_BLOCK_WHERE=reviews
    FAKE_BLOCK_FILE="$SB/critical-block.json"
    block_file critical-block "${FAKE_BLOCK/critical=0/critical=1}" \
        || die "the critical review block could not be written" "$FAKE_BLOCK_FILE"
    run_check 123 --evidence "$SB/missing.txt"
    want_line "a counted PR post with critical=1 and an unreadable file: MUST FIX is 1, exit 1" 1 \
        "  MUST FIX:   1"
    want_line "a counted PR post with critical=1 and an unreadable file: the findings contribution is shown" 1 \
        "  review-evidence findings: 1 added to MUST FIX"
    want_last "a counted PR post with critical=1 and an unreadable file: final verdict is incomplete" 1 \
        "Second-reader evidence incomplete"
    FAKE_BLOCK_FILE="$SB/block.json"
    run_check 123 --evidence "$SB/missing.txt"
    want "a clean counted PR post and an unreadable file: still counted, exit 2" 2 \
        "review-evidence counted=1 rejected=1 incomplete=1"
    want_last "a clean counted PR post and an unreadable file: final verdict is incomplete" 2 \
        "Second-reader evidence incomplete"
    want_not "a clean counted PR post and an unreadable file: no success message" 2 "No blocking issues found"
    run_check 123 --evidence "$SB/missing.txt" --require-evidence
    want_last "S3: a clean counted PR post and an unreadable file: --require-evidence exits 3" 3 \
        "Second-reader evidence incomplete"
    FAKE_EVIDENCE_IDS="Review-Evidence-Id: $(file_sha256 "$SB/evidence-two.txt")"
    run_check 123 --json --evidence "$SB/missing.txt" --evidence "$SB/evidence-two.txt"
    want_json "a clean counted PR post and a linked file still count after an unreadable file" 2 \
        '.must_fix == 0 and .review_evidence.counted == 2 and .review_evidence.rejected == 1
         and .review_evidence.incomplete == true
         and any(.review_evidence.blocks[]; .source == "'"$SB"'/evidence-two.txt" and .decision == "counted")'
    FAKE_EVIDENCE_IDS=""

    echo "--- --json ---"
    FAKE_BLOCK_WHERE=reviews
    run_check 123 --json
    want_json "--json: one JSON document on stdout with review_evidence" 0 \
        '.review_evidence.counted == 1 and .review_evidence.rejected == 0
         and .review_evidence.incomplete == false
         and .review_evidence.blocks[0].decision == "counted"
         and .must_fix == 0 and .should_fix == 0 and .inline == 0 and .summaries == 0
         and .stale == false and .latest_only == false and .repo == "owner/repo" and .pr == "123"
         and .head == "2222222" and .head_sha == "2222222222222222222222222222222222222222"'
    if grep -qF "=== Summary ===" <<<"$ERR" && ! grep -qF "=== Summary ===" <<<"$OUT"; then
        ok "--json: the usual lines go to stderr, none on stdout"
    else
        bad "--json: the usual lines go to stderr" "stderr: $(flat "$ERR")"
    fi
    FAKE_BLOCK_WHERE=none
    run_check 123 --json
    want_json "--json with no block: counted=0, exit 0" 0 '.review_evidence.counted == 0 and .review_evidence.blocks == []'
    run_check 123 --json --evidence "$SB/missing.txt"
    want_json "--json with an unreadable file: review_evidence.error names the path" 2 \
        '.review_evidence.error == "cannot read --evidence '"$SB"'/missing.txt: No such file or directory"
         and .review_evidence.counted == 0 and .review_evidence.rejected == 1
         and .review_evidence.blocks[0].decision == "rejected" and .review_evidence.incomplete == true'
    run_check '12"x\y' --json
    want_json "--json: a PR number with a quote and a backslash is escaped" 0 '.pr == "12\"x\\y"'

    echo "--- 3 つの endpoint とも全ページを取る ---"
    for where in reviews inline issue; do
        FAKE_BLOCK_WHERE=$where
        FAKE_BLOCK_PAGE=2
        run_check 123
        want "a block on the second page of the $where list is counted (--paginate)" 0 \
            "review-evidence counted=1 rejected=0"
    done
    FAKE_BLOCK_PAGE=1

    echo "--- 取得に失敗したとき ---"
    FAKE_BLOCK_WHERE=reviews
    FAKE_FAIL=issue
    run_check 123
    want_line "a failed endpoint: the count line ends with incomplete=1" 0 \
        "  review-evidence counted=1 rejected=0 incomplete=1"
    want "a failed endpoint: the surviving block still has its decision" 0 \
        "counted: vendors differ: reviewer zai-coding-plan/glm-4.6, zhipu, author claude-sonnet-4-5, anthropic"
    want_err "a failed endpoint: one line on stderr names it and the exit status" 0 \
        "review-evidence: fetch failed: issues/123/comments (exit 3)"
    want_last "S3: the final line says evidence is incomplete even with a counted block" 0 "Second-reader evidence incomplete"
    run_check 123 --require-evidence
    want_last "S3: --require-evidence exits 3 when fetching evidence is incomplete" 3 "Second-reader evidence incomplete"
    run_check 123 --json
    want_json "--json: a failed endpoint is incomplete and named in review_evidence.error" 0 \
        '.review_evidence.counted == 1 and .review_evidence.rejected == 0 and .review_evidence.incomplete == true
         and (.review_evidence.blocks | length) == 1 and .review_evidence.blocks[0].decision == "counted"
         and .review_evidence.error == "fetch failed: issues/123/comments (exit 3)"'
    FAKE_BOT_ISSUE_BODY=summary
    run_check 123 --latest-only
    want_line "a failed endpoint does not change the exit code: a stale review is still exit 2" 2 \
        "  review-evidence counted=1 rejected=0 incomplete=1"
    FAKE_BOT_ISSUE_BODY=""
    FAKE_FAIL="reviews inline issue"
    FAKE_FAIL_RC=1
    export FAKE_FAIL_RC
    run_check 123 --json
    want_json "--json: three failed endpoints give three errors in one line" 0 \
        '.review_evidence.counted == 0 and .review_evidence.incomplete == true
         and .review_evidence.error == "fetch failed: pulls/123/reviews (exit 1); fetch failed: pulls/123/comments (exit 1); fetch failed: issues/123/comments (exit 1)"'
    want_err_count "three failed endpoints: three lines on stderr" 0 3 '^review-evidence: fetch failed'
    unset FAKE_FAIL_RC
    FAKE_FAIL=""
    run_check 123
    want_line "no failure: the count line has no incomplete" 0 "  review-evidence counted=1 rejected=0"
    run_check 123 --require-evidence
    want "S3: --require-evidence accepts complete evidence" 0 "review-evidence counted=1 rejected=0"

    echo "--- PR の head は 40 桁の小文字 16 進と完全一致 ---"
    OTHER7="${FAKE_HEAD_SHA:0:7}$(printf '3%.0s' {1..33})"
    block_file bad-block "${FAKE_BLOCK/Reviewed-Head: $FAKE_HEAD_SHA/Reviewed-Head: $OTHER7}"
    FAKE_WITH_BAD_BLOCK=1
    run_check 123
    want "a block for another commit that shares the first 7 characters is rejected" 0 \
        "review-evidence counted=1 rejected=1"
    want "the rejected line carries both whole heads" 0 "Reviewed-Head ${OTHER7} != PR head ${FAKE_HEAD_SHA}"
    block_file bad-block "${FAKE_BLOCK/Reviewed-Head: $FAKE_HEAD_SHA/Reviewed-Head: $OTHER}"
    FAKE_WITH_BAD_BLOCK=0
    GOOD_HEAD="$FAKE_HEAD_SHA"
    FAKE_HEAD_SHA="${GOOD_HEAD}9"
    run_check 123
    want "a PR head of 41 characters: nothing is counted (the 41st is not cut off)" 0 \
        "review-evidence counted=0 rejected=0 incomplete=1"
    want_err "a PR head of 41 characters: one line on stderr names it" 0 \
        "review-evidence: PR head ${FAKE_HEAD_SHA} is not 40 lowercase hex characters"
    FAKE_HEAD_SHA="${GOOD_HEAD:0:7}"
    run_check 123 --json
    want_json "--json: a 7-character PR head makes Source 4 incomplete" 0 \
        '.review_evidence.counted == 0 and .review_evidence.rejected == 0 and .review_evidence.incomplete == true
         and .review_evidence.error == "PR head 2222222 is not 40 lowercase hex characters"'
    want_err_count "--json: a 7-character PR head has exactly one review-evidence diagnostic on stderr" 0 1 '^review-evidence:'
    FAKE_HEAD_SHA="ABCDEF0123456789ABCDEF0123456789ABCDEF01"
    run_check 123
    want "a PR head in capitals: Source 4 is incomplete" 0 "review-evidence counted=0 rejected=0 incomplete=1"
    FAKE_HEAD_SHA="$GOOD_HEAD"

    echo "--- 塊の中の行は Source 1〜3 の重大度の検出に入らない ---"
    FAKE_BLOCK_WHERE=none
    FAKE_BOT_BODY=block
    run_check 123
    want "a block inside a claude[bot] review body raises no MUST FIX (critical=0 is a count)" 0 \
        "review-evidence counted=1 rejected=0"
    want "a block inside a claude[bot] review body: MUST FIX stays 0" 0 "  MUST FIX:   0"
    FAKE_BOT_BODY=mustfix-block
    run_check 123
    want "a real MUST FIX line above the block is still found: exit 1" 1 "❌ MUST FIX items remain."
    FAKE_BOT_BODY=""
    FAKE_BOT_ISSUE_BODY=block
    run_check 123
    want "a block inside a claude[bot] issue comment raises no MUST FIX either" 0 "  MUST FIX:   0"
    want "a block inside a claude[bot] issue comment is still counted by Source 4" 0 \
        "review-evidence counted=1 rejected=0"
    FAKE_BOT_ISSUE_BODY=""

    echo "--- Findings を MUST FIX に加える ---"
    FAKE_BLOCK_WHERE=reviews
    for severity in critical high medium low; do
        block_file findings "${FAKE_BLOCK/"$severity=0"/"$severity=2"}"
        FAKE_BLOCK_FILE="$SB/findings.json"
        run_check 123 --json
        if [ "$severity" = low ]; then
            want_json "S1: low-only findings leave MUST FIX at 0 and exit 0" 0 \
                '.must_fix == 0 and .review_evidence.counted == 1'
        else
            want_json "S1: counted $severity findings add 2 to MUST FIX and exit 1" 1 \
                '.must_fix == 2 and .review_evidence.counted == 1'
        fi
    done
    block_file findings "${FAKE_BLOCK/'critical=0 high=0 medium=0 low=0'/'critical=2 high=3 medium=4 low=5'}"
    FAKE_BOT_MUST_FIX=1
    run_check 123
    want "S1: the human output names the review-evidence findings contribution" 1 "review-evidence findings"
    want_line "S1: the three severities add 9 to the existing MUST FIX count of 1" 1 "  MUST FIX:   10"
    run_check 123 --latest-only
    want "S1: a stale review takes precedence over blocking findings" 2 "Review still pending"
    FAKE_BOT_MUST_FIX=0
    block_file controlled "${FAKE_BLOCK/glm-4.6/before${control_chars}after}"
    FAKE_BLOCK_FILE="$SB/controlled.json"
    run_check 123
    if [ "$RC" -eq 0 ] && grep -qF 'has an unknown vendor' <<<"$OUT" \
        && grep -qF 'before' <<<"$OUT" && grep -qF 'after' <<<"$OUT" && both_out | no_raw_controls; then
        ok "S5(ii): the script's human output contains no raw controls from the reviewer model"
    else
        bad "S5(ii): the script's human output contains no raw controls from the reviewer model" \
            "rc=$RC; expected a rejection naming before/after without raw controls"
    fi
    FAKE_BLOCK_FILE="$SB/block.json"

    echo "--- exit code の意味は変わらない ---"
    FAKE_BOT_MUST_FIX=1
    FAKE_BLOCK_WHERE=reviews
    run_check 123
    want "a MUST FIX from claude[bot] is still exit 1 with evidence counted" 1 "review-evidence counted=1 rejected=0"
    want "the MUST FIX verdict is unchanged" 1 "❌ MUST FIX items remain."
    run_check 123 --latest-only
    want "a stale claude[bot] comment is still exit 2 with evidence counted" 2 "review-evidence counted=1 rejected=0"
    want "the stale verdict is unchanged" 2 "Review still pending"
    FAKE_BOT_MUST_FIX=0
    FAKE_BLOCK_WHERE=reviews
    run_check 123 --latest-only
    want "--latest-only: the block's own head decides, counted=1" 0 "review-evidence counted=1 rejected=0"

    echo "--- Source 4 が失敗しても、結果が大きくても、exit code は決まる ---"
    mkdir "$SB/format-failure" || die "the fake formatter directory could not be created" "$SB/format-failure"
    REVIEW_EVIDENCE_REAL_PYTHON=$(command -v python3) || die "python3 could not be located" "$PATH"
    export REVIEW_EVIDENCE_REAL_PYTHON
    cat >"$SB/format-failure/python3" <<'EOF' || die "the fake python3 could not be written" "$SB/format-failure"
#!/usr/bin/env bash
if [ "${1:-}" = -I ] && [ "${2:-}" = -c ]; then
    exit 7
fi
exec "$REVIEW_EVIDENCE_REAL_PYTHON" "$@"
EOF
    chmod +x "$SB/format-failure/python3" || die "the fake python3 could not be made executable" "$SB/format-failure"
    run_format_failure() {
        CHECK_PATH="$SB/format-failure:$PATH" FAKE_BLOCK_WHERE=reviews FAKE_BOT_ISSUE_BODY=summary \
            run_check 123 --latest-only
    }
    run_format_failure
    want_err_count "a formatter that dies: note_evidence_error reports it exactly once, stale exit 2" 2 1 \
        '^review-evidence: could not format the evidence result$'
    want "a formatter that dies: the stale verdict is still printed" 2 "Review still pending"
    want_line "a formatter that dies: Source 4 is incomplete" 2 \
        "  review-evidence counted=0 rejected=0 incomplete=1"

    FAKE_BLOCK_WHERE=none
    FAKE_BOT_ISSUE_BODY=summary
    run_check 123 --latest-only --json --evidence "$SB/missing.txt"
    want_json "an unreadable file: a stale review is still exit 2 and the JSON says why" 2 \
        '.stale == true and .review_evidence.counted == 0 and .review_evidence.rejected == 1
         and .review_evidence.incomplete == true
         and (.review_evidence.error | contains("cannot read --evidence"))'
    want_err_count "an unreadable file with a stale review: exactly one review-evidence line on stderr" 2 1 '^review-evidence'
    FAKE_BOT_MUST_FIX=1
    run_check 123 --json --evidence "$SB/missing.txt"
    want_json "an unreadable file with a legacy MUST FIX: still exit 1" 1 \
        '.must_fix == 1 and (.review_evidence.error | contains("cannot read --evidence"))'
    FAKE_BOT_MUST_FIX=0
    # a helper that dies: a copy of the script with a lib/review_evidence.py that exits 7
    mkdir -p "$SB/crash/lib" || die "the crashing helper could not be prepared" "$SB/crash"
    cp "$CHECK" "$SB/crash/" || die "the script could not be copied" "$CHECK"
    printf '#!/usr/bin/env python3\nimport sys\nsys.exit(7)\n' >"$SB/crash/lib/review_evidence.py"
    UNDER_TEST="$SB/crash/check-pr-reviews.sh"
    run_check 123 --latest-only
    want "a helper that dies (exit 7): Source 4 counted nothing; a stale review is still exit 2" 2 \
        "review-evidence counted=0 rejected=0 incomplete=1"
    want_err "a helper that dies: one line on stderr says the exit status" 2 \
        "review-evidence: lib/review_evidence.py exited 7"
    run_check 123 --json
    want_json "a helper that dies: the JSON names it and Source 4 is incomplete" 0 \
        '.review_evidence.error == "lib/review_evidence.py exited 7" and .review_evidence.incomplete == true
         and .review_evidence.counted == 0'
    UNDER_TEST="$CHECK"
    # A 900 KiB model keeps the JSON input below 1 MiB while making the result too large for one argument.
    HUGE=$(head -c 921600 /dev/zero | tr '\0' x)
    block_file huge "$({ head -n 2 <<<"$FAKE_BLOCK"; printf 'Reviewer-Model: %s\n' "$HUGE"
        tail -n +4 <<<"$FAKE_BLOCK"; })"
    FAKE_BLOCK_WHERE=reviews
    FAKE_BLOCK_FILE="$SB/huge.json"
    run_check 123 --latest-only --json
    want_json "a 900 KiB reviewer model with a stale review: the JSON is still printed, exit 2" 2 \
        '.stale == true and .review_evidence.counted == 0 and .review_evidence.rejected == 1
         and .review_evidence.incomplete == false
         and (.review_evidence.blocks[0].reviewer_model | length) == 921600'
    run_check 123 --latest-only
    want_line "a 900 KiB reviewer model without --json: a stale review is still exit 2" 2 \
        "  review-evidence counted=0 rejected=1"
    FAKE_BLOCK_FILE="$SB/block.json"
    FAKE_BLOCK_WHERE=none
    # no python3 on PATH: Source 4 cannot run, and the exit code is still the review's
    mkdir "$SB/nopy" || die "the directory without python3 could not be created" "$SB/nopy"
    for tool in bash jq dirname grep sed awk head tail cat mktemp rm; do
        path="$(command -v "$tool")" && ln -s "$path" "$SB/nopy/$tool"
    done
    CHECK_PATH="$SB/bin:$SB/nopy"
    run_check 123 --latest-only --json
    want_json "--json without python3: one document that says why; a stale review is still exit 2" 2 \
        '.error == "python3 is required for --json" and .stale == true
         and .review_evidence.counted == 0 and .review_evidence.incomplete == true
         and (.review_evidence.error | contains("python3"))'
    want_err "without python3: one line on stderr" 2 \
        "review-evidence: python3 or lib/review_evidence.py is missing next to this script"
    CHECK_PATH=""
    FAKE_BOT_ISSUE_BODY=""

    echo "--- usage と /bin/bash ---"
    run_check
    want_err "no PR number: usage on stderr, exit 1, names --evidence" 1 "[--evidence <file>]..."
    run_check 123 --evidence
    want_err "S5(iii): --evidence without a path is an input error (exit 2)" 2 "--evidence needs a file path"
    run_check 123 --evidence --json
    want_err "--evidence followed by a flag: usage on stderr, exit 2" 2 "[--evidence <file>]..."
    want_err "--evidence followed by a flag: nothing ran" 2 "--evidence needs a file path"
    want_err_not "--evidence followed by a flag: the PR was not read" 2 "=== PR #123"
    want_err "S5(iii): --evidence followed by a flag is an input error (exit 2)" 2 "--evidence needs a file path"
    if [ -x /bin/bash ]; then
        FAKE_BLOCK_WHERE=reviews
        SH=/bin/bash
        run_check 123
        want "the same under /bin/bash ($( /bin/bash --version 2>/dev/null | head -1 | cut -d' ' -f4-)): counted=1" 0 \
            "review-evidence counted=1 rejected=0"
        SH=bash
    fi

    # ---------------------------------------------------------------------------------------------
    echo ""
    echo "=== c. 赤の確かめ（Source 4 の無い版は counted=1 を出さない）==="
    # まず origin/develop から直す前の版を取り出す。取り出せない（浅い clone）か、既に
    # Source 4 を持つ（この変更が着地した後）場合は、現版から Source 4 の節を除いたものを
    # 使う。GIT_NO_LAZY_FETCH=1 は、object が無いときに network へ取りに行かないため。
    BEFORE="$SB/check-pr-reviews.before.sh"
    if GIT_NO_LAZY_FETCH=1 git -C "$ROOT" show origin/develop:scripts/check-pr-reviews.sh >"$BEFORE" 2>/dev/null \
        && ! grep -q '^# --- Source 4' "$BEFORE" && ! cmp -s "$BEFORE" "$CHECK"; then
        ORIGIN="origin/develop ($(GIT_NO_LAZY_FETCH=1 git -C "$ROOT" rev-parse --short origin/develop))"
    else
        ORIGIN=""
    fi
    FALLBACK="$SB/check-pr-reviews.without-source4.sh"
    awk '/^# --- Source 4: /{gone = 1} /^# --- Summary ---/{gone = 0} !gone' "$CHECK" >"$FALLBACK"
    # runs_source4 <script> — 実行の行に Source 4 かその helper があるとき 0。注釈行は見ない
    # （header の comment には Source 4 と書いてあるので、全文を探すと代わりの版が必ず赤になる）。
    runs_source4() { grep -v '^[[:space:]]*#' "$1" | grep -qE 'Source 4|review_evidence\.py'; }
    # red_check <script> <label> — 直す前の版が偽物の gh で summary まで走り、件数の行を出さない事
    red_check() {
        UNDER_TEST="$1"
        run_check 123
        UNDER_TEST="$CHECK"
        if ! bash -n "$1" 2>/dev/null; then
            bad "$2 does not parse" "$(flat "$ERR")"
        elif runs_source4 "$1"; then
            bad "$2 still runs Source 4" "the red check would prove nothing"
        elif [ "$RC" -ne 0 ] || ! grep -qF "=== Summary ===" <<<"$OUT"; then
            bad "$2 did not run to its summary on the fake gh" \
                "rc=$RC; stdout: $(flat "$OUT"); stderr: $(flat "$ERR")"
        elif grep -qF "review-evidence counted=" <<<"$OUT"; then
            bad "$2 prints a review-evidence line" "the red check would prove nothing; stdout: $(flat "$OUT")"
        else
            ok "$2 runs to its summary and prints no review-evidence line"
        fi
    }
    FAKE_BLOCK_WHERE=reviews
    if [ -n "$ORIGIN" ]; then
        red_check "$BEFORE" "pre-change script ($ORIGIN)"
    else
        echo "note: origin/develop does not provide the pre-change script here; the script below stands in"
    fi
    # 代わりの版は、origin/develop が何であっても毎回確かめる（着地後はこれだけが残る）。
    red_check "$FALLBACK" "the current script without its Source 4 section"
    run_check 123
    want "the same fake gh on the current script: counted=1" 0 "review-evidence counted=1 rejected=0"

    LOW_LIMIT="$SB/low-limit/check-pr-reviews.sh"
    mkdir -p "$SB/low-limit/lib" || die "the 1 MiB limit mutant could not be prepared" "$LOW_LIMIT"
    cp "$CHECK" "$LOW_LIMIT" || die "the script could not be copied" "$CHECK"
    mutate "$TOOL" "$SB/low-limit/lib/review_evidence.py" 'BODIES_LIMIT = 16 << 20' 'BODIES_LIMIT = 1 << 20' \
        || die "mutation low limit could not be applied" "$TOOL"
    UNDER_TEST="$LOW_LIMIT" run_large_bodies_check
    want_json "mutant low limit goes red at: script counts a block next to a 2 MiB post" 0 \
        '.review_evidence.counted == null and .review_evidence.incomplete == true
         and (.review_evidence.error | contains("is larger than 1 MiB"))'

    NO_FORMAT_NOTE="$SB/no-format-note/check-pr-reviews.sh"
    mkdir -p "$SB/no-format-note/lib" || die "the formatter error mutant could not be prepared" "$NO_FORMAT_NOTE"
    cp "$TOOL" "$SB/no-format-note/lib/review_evidence.py" || die "the helper could not be copied" "$TOOL"
    mutate "$CHECK" "$NO_FORMAT_NOTE" '|| note_evidence_error "could not format the evidence result"' '|| true' \
        || die "mutation formatter error could not be applied" "$CHECK"
    UNDER_TEST="$NO_FORMAT_NOTE" run_format_failure
    want_err_not "mutant formatter error goes red at: note_evidence_error reports it, stale exit 2" 2 \
        "review-evidence: could not format the evidence result"

    NO_MARKER="$SB/no-marker/check-pr-reviews.sh"
    mkdir -p "$SB/no-marker/lib" || die "the formatter mutant could not be prepared" "$NO_MARKER"
    cp "$TOOL" "$SB/no-marker/lib/review_evidence.py" || die "the helper could not be copied" "$TOOL"
    mutate "$CHECK" "$NO_MARKER" '" incomplete=1" if error else ""' '""' \
        || die "mutation incomplete could not be applied" "the anchor is not in the Source 4 text formatter"
    FAKE_FAIL=issue
    UNDER_TEST="$NO_MARKER"
    run_check 123
    if [ "$RC" -eq 0 ] && grep -qxF '  review-evidence counted=1 rejected=0' <<<"$OUT" \
        && ! grep -qF 'incomplete=1' <<<"$OUT" \
        && [ "$ERR" = 'review-evidence: fetch failed: issues/123/comments (exit 3)' ]; then
        ok "mutant incomplete goes red at: a failed endpoint: the count line ends with incomplete=1"
    else
        bad "mutant incomplete did not isolate the missing marker" "rc=$RC; stdout: $(flat "$OUT"); stderr: $(flat "$ERR")"
    fi
fi

# ---------------------------------------------------------------------------------------------
echo ""
echo "=== d. 赤の確かめ（単体）: 規則を 1 つずつ壊すと a が落ちる ==="
# この試験自身を、壊した review_evidence.py に対して走らせ直す。各変異で、指名した検査だけを
# 走らせて（REVIEW_EVIDENCE_FOCUS）、それが落ちることを実測する。
if [ -n "${IN_MUTANT:-}" ]; then
    : # 巻き返さない
else
    # red_if <name> <check that must fail> <exact text> <replacement>
    red_if() {
        local name="$1" must_fail="$2" mut="$SB/review_evidence.$1.py"
        if ! mutate "$TOOL" "$mut" "$3" "$4"; then
            bad "mutation $name could not be applied" "the anchor is not in review_evidence.py; update the mutation"
        elif REVIEW_EVIDENCE_TOOL="$mut" REVIEW_EVIDENCE_FOCUS="$must_fail" IN_MUTANT=1 bash "$0" \
            >"$SB/mutant.out" 2>&1; then
            bad "mutant $name stays green" "the check named below passed against the mutant, or no check carries that name: ${must_fail}"
        elif grep -qF "FAIL: ${must_fail}" "$SB/mutant.out"; then
            ok "mutant $name goes red at: ${must_fail}"
        else
            bad "mutant $name goes red, but not at: ${must_fail}" "$(grep '^FAIL:' "$SB/mutant.out" | tr '\n' '|')"
        fi
    }
    red_if same-model "rejected: the author's own model, even with a reason" \
        'if model_name(reviewer).casefold() == model_name(author).casefold():' 'if False:'
    red_if author-unknown "rejected: Author-Model unknown" \
        'if author.casefold() == "unknown":' 'if False:'
    red_if head "rejected: Reviewed-Head is another commit" \
        'if head_seen != head:' 'if False:'
    red_if read-only "rejected: Read-Only is the value of another tool" \
        'if keys["Read-Only"] != READ_ONLY_FOR_TOOL[tool]:' 'if False:'
    red_if vendor-prefix "counted: same vendor, another model, reason given" \
        '("glm", "zhipu"),' '("glx", "zhipu"),'
    red_if subagent-tool "rejected: claude-code is a Claude Code subagent: the same-vendor fallback does not count" \
        'if keys["Reviewer-Tool"] == "claude-code":' 'if False:'
    red_if model-space "rejected: a space in the reviewer's model name, even with a reason" \
        'space = whitespace_in(name)' 'space = None'
    red_if model-format "rejected: U+200B in the reviewer's model name" \
        'character.isspace() or unicodedata.category(character) == "Cf"' 'character.isspace()'
    red_if casefold "rejected: the author's model spelled with a long s, even with a reason" \
        'if model_name(reviewer).casefold() == model_name(author).casefold():' \
        'if model_name(reviewer).lower() == model_name(author).lower():'
    red_if reason-space "rejected: same vendor, another model, a reason of full-width spaces only" \
        'if not keys.get("Same-Vendor-Reason", "").strip():' 'if not keys.get("Same-Vendor-Reason", ""):'
    red_if value-space "rejected: a mandatory key whose value is full-width spaces only" \
        'empty = [key for key in MANDATORY_KEYS if not keys[key].strip()]' \
        'empty = [key for key in MANDATORY_KEYS if not keys[key]]'
    red_if evidence-size "a --evidence file over 1 MiB is not read: exit 2, names the path and the size" \
        'EVIDENCE_LIMIT = 1 << 20' 'EVIDENCE_LIMIT = 1 << 40'
    red_if evidence-kind "--evidence /dev/null: exit 2, it is not a regular file" \
        'if not stat.S_ISREG(status.st_mode):' 'if False:'
    red_if bodies-joined "two comments, each with half of the block: counted=0, no block spans comments" \
        'return [("%s[%d]" % (path, index), body) for index, body in enumerate(bodies)]' \
        'return [(path, "\n".join(bodies))]'
    red_if bodies-limit-low "$at_bodies_limit" 'BODIES_LIMIT = 16 << 20' 'BODIES_LIMIT = 1 << 20'
    red_if bodies-limit-high "$over_bodies_limit" 'BODIES_LIMIT = 16 << 20' 'BODIES_LIMIT = 17 << 20'
fi

if [ -z "${IN_MUTANT:-}" ]; then
    echo ""
    echo "=== e. 静的な確かめ（結果ファイル・キー一覧）==="
    # Linux の 1 引数の上限に頼らず、helper から整形までの結果ファイルの経路を見る。
    check_result_file() {
        python3 -I - "$1" <<'PY'
import re
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding="utf-8")
source = source.partition("# --- Source 4:")[2].partition("# --- Summary ---")[0]
source = re.sub(r"\\\n[ \t]*", " ", source)
helper = re.search(r'(?m)^[ \t]*python3 -I "\$EVIDENCE_PY"[^\n]* >"\$EVIDENCE_RESULT"(?:\s|$)', source)
capture = re.search(r'\$\([^\n]*"\$EVIDENCE_PY"', source)
formatter = re.search(
    r"""(?ms)^[ \t]*python3 -I -c '(.*?)\n'[ \t]+"\$JSON_OUTPUT"[ \t]+"\$EVIDENCE_RESULT"[ \t]""",
    source,
)
if not helper or capture:
    sys.exit("helper must write its JSON result to a file without command substitution")
if not formatter or not all(fragment in formatter[1] for fragment in (
    "mode, path, code, error, *fields = sys.argv[1:]",
    "with open(path,",
    "report = json.load(stream)",
)):
    sys.exit("formatter must read the JSON from the result file passed by path")
PY
    }

    check_evidence_keys() {
        python3 -I - "$1" "$2" <<'PY'
import ast
import re
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding="utf-8")
strip = source.partition("strip_review_evidence() {")[2].partition("\n}")[0]
start = re.search(r'if \(line ~ /\^\[ \\t\]\*([\w-]+)\[ \\t\]\*:', strip)
fields = re.search(r'if \(in_block && line ~ /\^\[ \\t\]\*\(([^)]+)\)\[ \\t\]\*:', strip)
script_keys = ({start[1]} if start else set()) | (set(fields[1].split("|")) if fields else set())

helper = ast.parse(Path(sys.argv[2]).read_text(encoding="utf-8"))
wanted = {"MANDATORY_KEYS", "OPTIONAL_KEYS"}
declarations = {
    target.id: ast.literal_eval(node.value)
    for node in helper.body if isinstance(node, ast.Assign)
    for target in node.targets if isinstance(target, ast.Name) and target.id in wanted
}
helper_keys = set().union(*declarations.values())
if not start or not fields or declarations.keys() != wanted or script_keys != helper_keys:
    sys.exit(f"script keys: {sorted(script_keys)}\nhelper keys: {sorted(helper_keys)}")
PY
    }

    if output=$(check_result_file "$CHECK" 2>&1); then
        ok "helper JSON reaches the formatter through a file"
    else
        bad "helper JSON reaches the formatter through a file" "$output"
    fi
    if output=$(check_evidence_keys "$CHECK" "$TOOL" 2>&1); then
        ok "severity filter keys match the helper's mandatory and optional keys"
    else
        bad "severity filter keys match the helper's mandatory and optional keys" "$output"
    fi

    # ADR の表の行を接頭辞ごとに展開し、helper の VENDORS と比べる。
    check_vendor_table() {
        python3 -I - "$1" "$2" <<'PY'
import ast
import re
import sys
from pathlib import Path

lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
start = lines.index("| Model name starts with | Vendor |")
adr = {}
fallback = None
for line in lines[start + 2:]:
    if not line.startswith("|"):
        break
    prefixes, vendor = (cell.strip() for cell in line.strip("|").split("|"))
    vendor = vendor.strip("`")
    if prefixes == "Anything else":
        fallback = vendor
        continue
    for cell in prefixes.split(","):
        prefix = re.fullmatch(r"`([^`]+)`", cell.strip())
        if not prefix or prefix[1] in adr:
            sys.exit(f"invalid or repeated ADR prefix: {cell!r}")
        adr[prefix[1]] = vendor

helper = ast.parse(Path(sys.argv[2]).read_text(encoding="utf-8"))
pairs = next(ast.literal_eval(node.value) for node in helper.body if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id == "VENDORS" for target in node.targets))
vendors = dict(pairs)
if not adr or len(vendors) != len(pairs) or fallback != "unknown":
    sys.exit(f"invalid vendor tables: ADR={adr!r} ({fallback!r} fallback), helper={pairs!r}")

diff = [f"{prefix}: ADR={adr.get(prefix)!r}, helper={vendors.get(prefix)!r}"
        for prefix in sorted(adr.keys() | vendors.keys()) if adr.get(prefix) != vendors.get(prefix)]
if diff:
    sys.exit("\n".join(diff))
PY
    }

    adr="$ROOT/docs/adr/008-second-reader-by-condition.md"
    if output=$(check_vendor_table "$adr" "$TOOL" 2>&1); then
        ok "S2: the ADR-008 vendor table matches the helper's VENDORS"
    else
        bad "S2: the ADR-008 vendor table matches the helper's VENDORS" "$output"
    fi
    changed_adr="$SB/adr-vendor.md"
    if ! mutate "$adr" "$changed_adr" '| `glm` | `zhipu` |' '| `glm` | `changed-vendor` |'; then
        bad "S2: changing only the ADR vendor is detected with both values" "the mutation did not apply"
    elif output=$(check_vendor_table "$changed_adr" "$TOOL" 2>&1); then
        bad "S2: changing only the ADR vendor is detected with both values" "the mutated table passed"
    elif [ "$output" = "glm: ADR='changed-vendor', helper='zhipu'" ]; then
        ok "S2: changing only the ADR vendor is detected with both values"
        printf '%s\n' "$output"
    else
        bad "S2: changing only the ADR vendor is detected with both values" "$output"
    fi

    argv_script="$SB/check-pr-reviews.argv.sh"
    if ! mutate "$CHECK" "$argv_script" \
        'python3 -I "$EVIDENCE_PY" "${EVIDENCE_ARGS[@]}" --json </dev/null >"$EVIDENCE_RESULT" 2>/dev/null' \
        'EVIDENCE_RESULT=$(python3 -I "$EVIDENCE_PY" "${EVIDENCE_ARGS[@]}" --json </dev/null 2>/dev/null)'; then
        bad "mutation argv could not be applied" "$CHECK"
    elif output=$(check_result_file "$argv_script" 2>&1); then
        bad "mutant argv stays green" "$argv_script"
    elif [ "$output" = "helper must write its JSON result to a file without command substitution" ]; then
        ok "mutant argv goes red at: helper JSON reaches the formatter through a file"
    else
        bad "mutant argv failed for an unexpected reason" "$output"
    fi

    missing_key_script="$SB/check-pr-reviews.missing-key.sh"
    if ! mutate "$CHECK" "$missing_key_script" '|Same-Vendor-Reason)' ')'; then
        bad "mutation missing key could not be applied" "$CHECK"
    elif output=$(check_evidence_keys "$missing_key_script" "$TOOL" 2>&1); then
        bad "mutant missing key stays green" "$missing_key_script"
    elif grep -q '^script keys:' <<<"$output" && grep -q "^helper keys: .*'Same-Vendor-Reason'" <<<"$output"; then
        ok "mutant missing key goes red at: severity filter keys match the helper"
        printf '%s\n' "$output"
    else
        bad "mutant missing key failed for an unexpected reason" "$output"
    fi
fi

# ---------------------------------------------------------------------------------------------
echo ""
echo "=== f. 読み手の表の 3 か所（code・ADR-008・rules）が同じ道具を挙げる ==="
# 同じ事実が 3 か所にある: review_evidence.py の READ_ONLY_FOR_TOOL（強制の側）、ADR-008 の
# 表と塊の見本、rules/delegation.md の表と塊の見本。片方だけ変えると、両方の値を挙げて落ちる。
# link_check <review_evidence.py> <ADR-008> <delegation.md> — 一致で 0、食い違いで 1（両側を出す）
# 限り: この照らしは字を比べる。文書が表として描かれる事（Markdown の表示）までは見ない（人の査読で見る）。
link_check() {
    python3 -I - "$@" <<'PY'
import importlib.util
import re
import sys

code_path, adr_path, rules_path = sys.argv[1:4]
spec = importlib.util.spec_from_file_location("review_evidence_under_test", code_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
code_tools = set(mod.READ_ONLY_FOR_TOOL)
code_values = set(mod.READ_ONLY_FOR_TOOL.values())


def template(text, key):
    m = re.search(r"^%s: <?([^>\n]*)>?$" % key, text, re.M)
    return {v.strip() for v in m.group(1).split("|")} if m else set()


# One place for each counted tool: the table name, the launch command both documents must show,
# and the Read-Only value the code accepts. Both documents and the code are compared with it.
PAIRS = {
    "codex": ("Codex CLI", "`codex exec -s read-only`", "codex-sandbox=read-only"),
    "opencode": ("OpenCode 2.x", "`opencode2 run --agent review`", "opencode-agent=review"),
    "claude-code": ("Claude Code", "Subagent with only `Read`, `Grep`, `Glob`", "claude-tools=Read,Grep,Glob"),
    "grok": ("Grok", "`grok -p --sandbox read-only`", "grok-sandbox=read-only"),
}

problems = []
if set(PAIRS) != code_tools:
    problems.append(f"pair table tools {sorted(PAIRS)} != code {sorted(code_tools)}")
for tool, (row, launch, value) in PAIRS.items():
    got = mod.READ_ONLY_FOR_TOOL.get(tool)
    if got is not None and got != value:
        problems.append(f"{tool}: code Read-Only {got!r} != pair table {value!r}")
# The official reader table is the block between the two marker lines, and nothing else in the file.
# Every line in it is compared with a line built from PAIRS: the header, the separator, then one row per
# counted tool and one per ineligible tool, in that order, each in the canonical `| a | b | c |` form.
BEGIN = "<!-- reader-table:begin (tests/test-review-evidence.sh compares every line up to the end marker) -->"
END = "<!-- reader-table:end -->"
INELIGIBLE = [("Cursor", "`cursor-agent -p --mode plan` / `cursor-agent -p --mode ask`")]
LAYOUT = {
    # name: (header, column count, eligible word, ineligible word)
    "ADR-008": ("| Tool | Launch method | Eligibility | Version | Observed result |", 5, "Eligible", "Ineligible"),
    "rules": ("| ツール | 起こし方 | 可否 |", 3, "可", "不可"),
}
expected_rows = [(row, launch, True) for row, launch, _ in PAIRS.values()] + [(r, l, False) for r, l in INELIGIBLE]
for name, path in (("ADR-008", adr_path), ("rules", rules_path)):
    header, ncols, yes, no = LAYOUT[name]
    lines = open(path, encoding="utf-8").read().splitlines()
    nb, ne = lines.count(BEGIN), lines.count(END)
    if nb != 1 or ne != 1 or lines.index(BEGIN) > lines.index(END):
        problems.append(f"{name}: reader-table markers begin={nb} end={ne} (expected one each, begin first)")
        continue
    # A marker inside a fenced code block is example text, not the table (CommonMark: a fence closes on
    # the same character, at least as long, with nothing after it). The markers start at column 0, so an
    # indented code block cannot hold them (the exact line match above already requires that).
    fence = ""
    fenced_at = {}
    for k, ln in enumerate(lines):
        m = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", ln)
        if m and not fence:
            fence = m.group(1)
        elif m and fence and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
            fence = ""
        elif ln in (BEGIN, END):
            fenced_at[ln] = bool(fence)
    for marker, inside in fenced_at.items():
        if inside:
            problems.append(f"{name}: reader-table marker {marker[:28]!r}... is inside a code fence")
    # Outside the markers, no other table may carry the official header (cells compared after trimming
    # spaces), so a look-alike table cannot sit next to the official one.
    def cells_of(ln):
        t = ln.strip()
        t = t[1:] if t.startswith("|") else t
        t = t[:-1] if t.endswith("|") else t
        return [c.strip() for c in t.split("|")]
    want_header = cells_of(header)
    b, e = lines.index(BEGIN), lines.index(END)
    for k, ln in enumerate(lines):
        if (k <= b or k >= e) and "|" in ln and cells_of(ln) == want_header:
            problems.append(f"{name}: line {k + 1} {ln!r} repeats the reader table header outside the markers")
    body = lines[lines.index(BEGIN) + 1 : lines.index(END)]
    separator = "| " + " | ".join(["---"] * ncols) + " |"
    want = [header, separator] + [None] * len(expected_rows)
    if len(body) != len(want):
        problems.append(f"{name}: reader table has {len(body)} lines, expected {len(want)} (header, separator, {len(expected_rows)} rows)")
    for k, line in enumerate(body[: len(want)]):
        if k < 2:
            if line != want[k]:
                problems.append(f"{name}: reader table line {k + 1} {line!r} != expected {want[k]!r}")
            continue
        row, launch, eligible = expected_rows[k - 2]
        cells = [c.strip() for c in line[1:-1].split("|")] if line.startswith("| ") and line.endswith(" |") else []
        canonical = "| " + " | ".join(cells) + " |"
        if len(cells) != ncols or line != canonical:
            problems.append(f"{name}: reader table line {k + 1} is not a {ncols}-cell row in canonical form: {line!r}")
            continue
        got = (cells[0], cells[1], cells[2])
        exp = (row, launch, yes if eligible else no)
        if got != exp:
            problems.append(f"{name}: reader table row {k - 1} {got!r} != expected {exp!r}")
    for key in ("Reviewer-Tool", "Read-Only"):
        n = sum(1 for ln in lines if ln.startswith(key + ": "))
        if n != 1:
            problems.append(f"{name}: {n} lines start with {key + ': '!r}, expected 1 (the evidence template)")
    text = "\n".join(lines)
    tools = template(text, "Reviewer-Tool")
    values = template(text, "Read-Only")
    if tools != code_tools:
        problems.append(f"{name} Reviewer-Tool {sorted(tools)} != code {sorted(code_tools)}")
    if values != code_values:
        problems.append(f"{name} Read-Only {sorted(values)} != code {sorted(code_values)}")
for p in problems:
    print(p)
sys.exit(1 if problems else 0)
PY
}
ADR="$ROOT/docs/adr/008-second-reader-by-condition.md"
RULES="$ROOT/rules/delegation.md"
CODE="$ROOT/scripts/lib/review_evidence.py"
if out=$(link_check "$CODE" "$ADR" "$RULES" 2>&1); then
    ok "the three places list the same reader tools and Read-Only values"
else
    bad "the three places disagree" "$(flat "$out")"
fi
# 赤の確かめ: 1 か所だけから grok を外した写しは、両側の値を挙げて落ちる。
mkdir -p "$SB/link"
grep -v '"grok": "grok-sandbox=read-only",' "$CODE" >"$SB/link/code.py"
grep -v '^| Grok |' "$ADR" >"$SB/link/adr.md"
sed 's/ | grok$//; s/ | grok-sandbox=read-only>$/>/' "$RULES" >"$SB/link/rules.md"
# mutate <label> <src> <dst> <sed script>: write the mutant and fail loudly when the sed changed nothing
# (a mutant that silently equals the source would let a one-sided check pass for the wrong reason).
mutate() {
    sed "$4" "$2" >"$3"
    if cmp -s "$2" "$3"; then
        bad "mutation did not apply: $1" "sed '$4' left $2 unchanged"
        return 1
    fi
    return 0
}
# 起こし方と値の組の変異: 2 文書とも plan に、ADR だけ plan に、code の値だけ plan の値に。
# shellcheck disable=SC2016  # the backticks are literal Markdown in the table cell
TO_PLAN='s/^| Grok | `grok -p --sandbox read-only` |/| Grok | `grok -p --permission-mode plan` |/'
mutate "ADR-008 to plan" "$ADR" "$SB/link/adr-plan.md" "$TO_PLAN"
mutate "rules to plan" "$RULES" "$SB/link/rules-plan.md" "$TO_PLAN"
mutate "code value to plan" "$CODE" "$SB/link/code-plan.py" 's/"grok": "grok-sandbox=read-only",/"grok": "grok-permission=plan",/'
# expect_red <label> <pattern...> -- <code> <adr> <rules>: the mutant must fail and name every pattern.
expect_red() {
    local label=$1; shift
    local patterns=()
    while [ "$1" != "--" ]; do patterns+=("$1"); shift; done
    shift
    local out
    if out=$(link_check "$1" "$2" "$3" 2>&1); then
        bad "$label stays green" "$1 $2 $3"
        return
    fi
    local p
    for p in "${patterns[@]}"; do
        if ! grep -q -- "$p" <<<"$out"; then
            bad "$label failed without naming $p" "$(flat "$out")"
            return
        fi
    done
    ok "$label goes red: $(flat "$out")"
}
ROW_PLAN="reader table row 4 ('Grok', '\`grok -p --permission-mode plan\`'"
expect_red "plan mutant (both documents)" "ADR-008: $ROW_PLAN" "rules: $ROW_PLAN" -- "$CODE" "$SB/link/adr-plan.md" "$SB/link/rules-plan.md"
expect_red "plan mutant (ADR-008 only)" "ADR-008: $ROW_PLAN" -- "$CODE" "$SB/link/adr-plan.md" "$RULES"
expect_red "plan mutant (code only)" "grok: code Read-Only 'grok-permission=plan' != pair table 'grok-sandbox=read-only'" \
    -- "$SB/link/code-plan.py" "$ADR" "$RULES"
# 読み手の入力（2 回目）: 正式の表を plan にし、その前に元の Grok の行を持つ例の表を置く。例の行を拾って通ってはいけない。
for doc in ADR RULES; do
    src=$([ "$doc" = ADR ] && echo "$SB/link/adr-plan.md" || echo "$SB/link/rules-plan.md")
    {
        printf '例の表（正式の表ではない）:\n\n| Example | Launch | x |\n| --- | --- | --- |\n'
        # shellcheck disable=SC2016  # literal Markdown backticks
        printf '| Grok | `grok -p --sandbox read-only` | x |\n\n'
        cat "$src"
    } >"$SB/link/$doc-decoy.md"
done
for doc in ADR RULES; do
    if ! python3 -I - "$SB/link/$doc-decoy.md" <<'CHK'
import sys
lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
decoy = "| Grok | `grok -p --sandbox read-only` | x |"
begin = next(k for k, ln in enumerate(lines) if ln.startswith("<!-- reader-table:begin"))
sys.exit(0 if decoy in lines[:begin] else 1)
CHK
    then
        bad "decoy row was not created before the markers" "$SB/link/$doc-decoy.md"
    fi
done
expect_red "decoy example row before the plan tables" "ADR-008: $ROW_PLAN" "rules: $ROW_PLAN" \
    -- "$CODE" "$SB/link/ADR-decoy.md" "$SB/link/RULES-decoy.md"
# 読み手の入力（3 回目の 4 つ）: 文書を少し変えて、正式の表を取り違えさせる形。どれも印の中の比べで落ちる。
# fixture <kind> <src> <dst>: one exact edit per kind; exits non-zero when the edit does not apply.
fixture() {
    python3 -I - "$@" <<'FIX'
import sys
kind, src, dst = sys.argv[1:4]
text = open(src, encoding="utf-8").read()
HEADER = "| ツール | 起こし方 | 可否 |"
GROK = "| Grok | `grok -p --sandbox read-only` | 可 |"
CURSOR = "| Cursor | `cursor-agent -p --mode plan` / `cursor-agent -p --mode ask` | 不可 |"
def once(t, a, b):
    if t.count(a) != 1:
        sys.exit(f"fixture {kind}: {a!r} found {t.count(a)} times")
    return t.replace(a, b)
if kind == "header-2sp":
    # the original header, separator and four counted rows, with `x` as the verdict (the reader's exact input)
    rows = text[text.index(HEADER):text.index(CURSOR)].rstrip("\n").split("\n")
    original = "\n".join(rows[:2] + [r.replace(" | 可 |", " | x |") for r in rows[2:]])
    text = once(text, GROK, "| Grok | `grok -p --permission-mode plan` | 可 |")
    text = once(text, HEADER, "| ツール  | 起こし方 | 可否 |")
    text += "\n```text\n" + original + "\n```\n"
elif kind == "row-no-pipe":
    text = once(text, CURSOR, CURSOR + "\nGrok | `grok -p --permission-mode plan` | 可 |")
elif kind == "fenced-lookalike":
    begin = next(ln for ln in text.splitlines() if ln.startswith("<!-- reader-table:begin"))
    end = "<!-- reader-table:end -->"
    block = text[text.index(begin):text.index(end) + len(end)]
    lookalike = "| ツール  | 起こし方 | 可否 |\n| --- | --- | --- |\n| Grok | `grok -p --permission-mode plan` | 可 |"
    text = once(text, block, "```\n" + block + "\n```\n\n" + lookalike)
elif kind == "separator":
    text = once(text, HEADER + "\n| --- | --- | --- |", HEADER + "\n| x | x | x |")
elif kind == "verdict-elsewhere":
    text = once(text, GROK, "| Grok | `grok -p --sandbox read-only` | 不可 |")
    text += "\n| 項目 | 内容 | 可否 |\n| --- | --- | --- |\n| 注記 | x | 可 |\n"
else:
    sys.exit(f"unknown fixture {kind}")
open(dst, "w", encoding="utf-8").write(text)
FIX
}
for kind in header-2sp row-no-pipe separator verdict-elsewhere fenced-lookalike; do
    fixture "$kind" "$RULES" "$SB/link/rules-$kind.md" || bad "fixture $kind did not apply" "$RULES"
done
expect_red "reader input: header with two spaces, original table in a code block" \
    "rules: reader table line 1 '| ツール  | 起こし方 | 可否 |'" -- "$CODE" "$ADR" "$SB/link/rules-header-2sp.md"
expect_red "reader input: a row without the leading pipe after Cursor" \
    "rules: reader table has 8 lines, expected 7" -- "$CODE" "$ADR" "$SB/link/rules-row-no-pipe.md"
expect_red "reader input: markers and table inside a code fence, a look-alike plan table after it" \
    "rules: reader-table marker '<!-- reader-table:begin (tes'... is inside a code fence" \
    "rules: reader-table marker '<!-- reader-table:end -->'... is inside a code fence" \
    "repeats the reader table header outside the markers" -- "$CODE" "$ADR" "$SB/link/rules-fenced-lookalike.md"
expect_red "reader input: separator row of x" \
    "rules: reader table line 2 '| x | x | x |'" -- "$CODE" "$ADR" "$SB/link/rules-separator.md"
expect_red "reader input: Grok ineligible, an eligible note in another table" \
    "rules: reader table row 4 ('Grok', '\`grok -p --sandbox read-only\`', '不可')" -- "$CODE" "$ADR" "$SB/link/rules-verdict-elsewhere.md"
# 読み手の入力（2 回目）: rules の行の頭が「| Grok  |」（空き 2 つ）だと、plan への置き換えは当たらない。黙って通らず、当たらなかった事で落ちる。
sed 's/^| Grok |/| Grok  |/' "$RULES" >"$SB/link/rules-2sp.md"
FAIL_BEFORE=$FAIL
mutate "rules (two spaces) to plan" "$SB/link/rules-2sp.md" "$SB/link/rules-2sp-plan.md" "$TO_PLAN" >/dev/null
if [ "$FAIL" -eq $((FAIL_BEFORE + 1)) ]; then
    FAIL=$FAIL_BEFORE
    ok "a mutation that does not apply (two spaces after Grok) is reported, not passed"
else
    bad "a mutation that does not apply was not reported" "rules-2sp"
fi
for mutant in "code:$SB/link/code.py:$ADR:$RULES" "ADR-008:$CODE:$SB/link/adr.md:$RULES" "rules:$CODE:$ADR:$SB/link/rules.md"; do
    IFS=: read -r label c a r <<<"$mutant"
    if out=$(link_check "$c" "$a" "$r" 2>&1); then
        bad "mutant without grok in $label stays green" "$c $a $r"
    elif grep -q "grok" <<<"$out" && grep -q "!=" <<<"$out"; then
        ok "mutant without grok in $label goes red: $(flat "$out")"
    else
        bad "mutant without grok in $label failed for an unexpected reason" "$(flat "$out")"
    fi
done

echo ""
echo "---"
echo "pass=$PASS fail=$FAIL skip=$SKIP"
[ "$FAIL" -eq 0 ]
