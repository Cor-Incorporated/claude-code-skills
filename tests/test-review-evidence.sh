#!/usr/bin/env bash
# Review-Evidence v1 の塊を数える部分の試験。
#
#   a. scripts/lib/review_evidence.py — 単体。どの塊が数えられ、どれが拒まれるか。
#   b. scripts/check-pr-reviews.sh の Source 4 — 結合。gh を一時 dir の偽物に差し替える。
#   c. 赤の確かめ（結合）。Source 4 を持たない版は、同じ偽物の gh で
#      `review-evidence counted=1` を出さない（直す前は b の期待が落ちる事の証明）。
#   d. 赤の確かめ（単体）。review_evidence.py の規則を 1 つずつ壊すと a が落ちる。
#
# 偽物の gh は `--jq` の式を実物の jq で評価する（gh と同じ式を通すため）。jq が無い環境では
# b と c は走らず SKIP として数える。実ネットワークも実行者の gh 認証も使わない。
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

# run_tool [tool args...] — TEXT を stdin に流す。OUT (stdout と stderr) と RC を残す。
run_tool() {
    local rc=0
    OUT=$(printf '%s\n' "$TEXT" | python3 -I "$TOOL" "$@" 2>&1) || rc=$?
    RC=$rc
}

# assert_result <name> <counted> <rejected> [reason substring] — 直近の実行。
# 件数の行、塊ごとの行の本数 (counted + rejected)、exit (1 件以上で 0、0 件で 3) を見る。
assert_result() {
    local name="$1" want_counted="$2" want_rejected="$3" want_reason="${4:-}" want_rc=0 lines
    if [ "$want_counted" -eq 0 ]; then want_rc=3; fi
    lines=$(grep -cE '^(counted|rejected): ' <<<"$OUT")
    if [ "$RC" -eq "$want_rc" ] \
        && grep -qx "review-evidence counted=${want_counted} rejected=${want_rejected}" <<<"$OUT" \
        && [ "$lines" -eq $((want_counted + want_rejected)) ] \
        && { [ -z "$want_reason" ] || grep -qF -- "$want_reason" <<<"$OUT"; }; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}), block lines=${lines} (want $((want_counted + want_rejected))); output: $(flat "$OUT")"
    fi
}

# expect_block <name> <counted> <rejected> <reason substring or ""> [block args...]
expect_block() {
    local name="$1" want_counted="$2" want_rejected="$3" want_reason="$4"
    shift 4
    if ! TEXT="$(block "$@")"; then
        bad "$name" "the block helper refused the arguments"
        return
    fi
    run_tool --head "$HEAD"
    assert_result "$name" "$want_counted" "$want_rejected" "$want_reason"
}

# expect_run <name> <counted> <rejected> [reason substring] — TEXT に合わせて直近の結果を見る
expect_run() {
    run_tool --head "$HEAD"
    assert_result "$1" "$2" "$3" "${4:-}"
}

# expect_text <name> <text> <counted> <rejected> [reason substring]
expect_text() {
    TEXT="$2"
    expect_run "$1" "$3" "$4" "${5:-}"
}

# assert_rc <name> <rc> [substring of OUT]
assert_rc() {
    local name="$1" want_rc="$2" want="${3:-}"
    if [ "$RC" -eq "$want_rc" ] && { [ -z "$want" ] || grep -qF -- "$want" <<<"$OUT"; }; then
        ok "$name"
    else
        bad "$name" "rc=$RC (want ${want_rc}); output: $(flat "$OUT")"
    fi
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

echo "--- vendor の見分け（author / reviewer / 数えるか / 理由）---"
# 接頭辞は `/` の前を外して頭で決める。大文字小文字は区別しない。kimi-k2 の行は規則の
# 文言どおり（Author・Reviewer のどちらかの vendor が unknown なら数えない。ADR-008）。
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

echo "--- head・道具・形 ---"
expect_block "rejected: Reviewed-Head is another commit" 0 1 \
    "Reviewed-Head ${OTHER} != PR head ${HEAD}" Reviewed-Head=$OTHER
expect_block "rejected: Reviewed-Head is a 7-character short sha" 0 1 \
    "is not 40 lowercase hex" Reviewed-Head=abc1234
expect_block "rejected: Reviewed-Head is uppercase hex" 0 1 "is not 40 lowercase hex" Reviewed-Head=$UPPER
expect_block "rejected: Reviewer-Tool cursor" 0 1 \
    "Reviewer-Tool cursor is not one of claude-code, codex, opencode" Reviewer-Tool=cursor
expect_block "rejected: Read-Only is the value of another tool" 0 1 \
    "Read-Only opencode-agent=review is not codex-sandbox=read-only, the value for codex" \
    Read-Only=opencode-agent=review
expect_block "counted: opencode with opencode-agent=review" 1 0 "" \
    Reviewer-Tool=opencode Read-Only=opencode-agent=review
expect_block "counted: claude-code with claude-tools=Read,Grep,Glob" 1 0 "" \
    Reviewer-Tool=claude-code Read-Only=claude-tools=Read,Grep,Glob
expect_block "rejected: a mandatory key is missing" 0 1 "missing keys: Findings" omit=Findings
expect_block "rejected: a mandatory key is empty" 0 1 "empty keys: Reviewed-At" Reviewed-At=
expect_block "rejected: another version of the shape" 0 1 "Review-Evidence v2 is not v1" Review-Evidence=v2

echo "--- 塊の区切り ---"
expect_text "no text at all: counted=0 rejected=0, exit 3" "" 0 0
expect_text "key lines without a Review-Evidence line are not a block" "$(block | tail -n +2)" 0 0
TEXT="$(block)
$(block Reviewed-Head=$OTHER)"
expect_run "one counted and one rejected block in one text" 1 1 "!= PR head"
TEXT="$(block)
$(block Author-Model=human)"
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

echo "--- exit code と引数 ---"
TEXT="$(block)"
run_tool --head abc1234
assert_rc "--head that is not 40 hex: exit 2, names the value" 2 \
    "review-evidence error: --head must be 40 lowercase hex characters, got abc1234"
run_tool --head "$UPPER"
assert_rc "--head in uppercase: exit 2" 2
run_tool
assert_rc "no --head: exit 2" 2
run_tool --head "$HEAD" --help
assert_rc "--help: exit 0 and shows --head" 0 "--head SHA"
TEXT=""
run_tool --head "$HEAD"
assert_result "nothing to read: counted=0 rejected=0, exit 3" 0 0

echo "--- --evidence ---"
printf '%s\n' "$(block)" >"$SB/one.txt"
printf '%s\n' "$(block Author-Model=human)" >"$SB/two.txt"
TEXT=""
run_tool --head "$HEAD" --evidence "$SB/one.txt"
assert_result "--evidence FILE is read when stdin is empty, and named in the line" 1 0 "[$SB/one.txt:1]"
TEXT="$(block)"
run_tool --head "$HEAD" --evidence "$SB/two.txt"
assert_result "stdin and --evidence FILE are read together" 2 0 "[$SB/two.txt:1]"
TEXT=""
run_tool --head "$HEAD" --evidence "$SB/one.txt" --evidence "$SB/two.txt"
assert_result "--evidence twice" 2 0
run_tool --head "$HEAD" --evidence "$SB/missing.txt"
assert_rc "--evidence FILE that cannot be read: exit 2, names the path" 2 \
    "cannot read --evidence $SB/missing.txt"
OUT=$(python3 -I "$TOOL" --head "$HEAD" --evidence "$SB/one.txt" 0<&- 2>&1); RC=$?
assert_rc "a closed stdin is empty; the file still counts" 0 "review-evidence counted=1 rejected=0"

if [ "$HAVE_JQ" -eq 1 ]; then
    TEXT="$(block)"
    run_tool --head "$HEAD" --json
    if printf '%s' "$OUT" | jq -e \
        '.counted == 1 and .rejected == 0 and (.blocks | length) == 1
         and .blocks[0].decision == "counted" and .blocks[0].source == "stdin" and .blocks[0].line == 1
         and .blocks[0].reviewer_tool == "codex" and .blocks[0].reviewer_model == "gpt-5"
         and .blocks[0].author_model == "glm-5.4" and .blocks[0].reviewed_head == "'"$HEAD"'"
         and .blocks[0].read_only == "codex-sandbox=read-only"' >/dev/null 2>&1 \
        && [ "$RC" -eq 0 ]; then
        ok "--json: the same result as one JSON object"
    else
        bad "--json" "rc=$RC; output: $(flat "$OUT")"
    fi
    run_tool --head abc1234 --json
    if printf '%s' "$OUT" | jq -e '.error == "--head must be 40 lowercase hex characters, got abc1234" and .counted == null and .rejected == null and .blocks == []' >/dev/null 2>&1 \
        && [ "$RC" -eq 2 ]; then
        ok "--json: a bad --head is a JSON error object, exit 2"
    else
        bad "--json on a bad --head" "rc=$RC; output: $(flat "$OUT")"
    fi
else
    skip "jq not found: the --json output of review_evidence.py was not parsed"
fi

# ---------------------------------------------------------------------------------------------
echo ""
echo "=== b. check-pr-reviews.sh Source 4（結合）==="
if [ -n "${IN_MUTANT:-}" ]; then
    : # a mutant run (節 d) repeats section a only
elif [ "$HAVE_JQ" -eq 0 ]; then
    skip "jq not found: the fake gh cannot evaluate --jq; the integration checks did not run"
else
    mkdir -p "$SB/bin"
    # fake gh — canned answers only. Every --jq expression is evaluated by the real jq, so the
    # script under test sees what the real gh prints for the same expression. It reads:
    #   gh repo view --json nameWithOwner -q .nameWithOwner
    #   gh pr view <pr> --json headRefOid|updatedAt -q .<field>
    #   gh api repos/<repo>/<endpoint> --jq <expression>
    cat >"$SB/bin/gh" <<'EOF'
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
if [ "${1:-}" = api ] && [ "${3:-}" = --jq ]; then
    repo="${FAKE_REPO:-owner/repo}"
    case "$2" in
        "repos/$repo/pulls/"*"/reviews") kind=reviews ;;
        "repos/$repo/pulls/"*"/comments") kind=inline ;;
        "repos/$repo/issues/"*"/comments") kind=issue ;;
        *) echo "fake gh: unexpected endpoint: $2" >&2; exit 1 ;;
    esac
    # one empty review by claude[bot] always; the block where FAKE_BLOCK_WHERE says so;
    # a block with another head when FAKE_WITH_BAD_BLOCK is 1;
    # a MUST FIX comment by claude[bot] when FAKE_BOT_MUST_FIX is 1. All before the push time.
    data=$(jq -n --arg kind "$kind" --arg where "${FAKE_BLOCK_WHERE:-none}" \
        --arg bad "${FAKE_WITH_BAD_BLOCK:-0}" --arg mustfix "${FAKE_BOT_MUST_FIX:-0}" \
        --arg block "$FAKE_BLOCK" --arg other "$FAKE_BAD_BLOCK" --arg sha "$FAKE_HEAD_SHA" \
        --arg before "$FAKE_BEFORE" '
        def someone(body): {user: {login: "someone"}, body: body, submitted_at: $before, created_at: $before, commit_id: $sha};
        def bot(body): {user: {login: "claude[bot]"}, body: body, submitted_at: $before, created_at: $before, commit_id: $sha};
        (if $kind == "reviews" then [bot("")] else [] end)
        + (if $kind == $where then [someone("second read done\n\n" + $block)] else [] end)
        + (if $bad == "1" and $kind == "issue" then [someone($other)] else [] end)
        + (if $mustfix == "1" and $kind == "issue" then [bot("MUST FIX: the thing")] else [] end)
    ')
    printf '%s' "$data" | jq -r "$4"
    exit $?
fi
echo "fake gh: unexpected command: $*" >&2
exit 1
EOF
    chmod +x "$SB/bin/gh"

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
Findings: critical=0 high=0 medium=1 low=0"
    FAKE_BAD_BLOCK="${FAKE_BLOCK/Reviewed-Head: $FAKE_HEAD_SHA/Reviewed-Head: $OTHER}"
    FAKE_BLOCK_WHERE=none
    FAKE_WITH_BAD_BLOCK=0
    FAKE_BOT_MUST_FIX=0
    export FAKE_HEAD_SHA FAKE_PUSH_TIME FAKE_BEFORE FAKE_BLOCK FAKE_BAD_BLOCK
    export FAKE_BLOCK_WHERE FAKE_WITH_BAD_BLOCK FAKE_BOT_MUST_FIX

    # run_check [args...] — $UNDER_TEST を "$SH" で偽物の gh に差し替えて走らせる。
    # OUT (stdout), ERR (stderr), RC を残す。
    run_check() {
        local rc=0
        OUT=$(PATH="$SB/bin:$PATH" "$SH" "$UNDER_TEST" "$@" 2>"$SB/stderr") || rc=$?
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
    # want_err <name> <rc> <substring of stderr>
    want_err() {
        if [ "$RC" -eq "$2" ] && grep -qF -- "$3" <<<"$ERR"; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stderr should contain: $3; stderr: $(flat "$ERR")"
        fi
    }
    # want_json <name> <rc> <jq filter> — the whole stdout must be one JSON document
    want_json() {
        if [ "$RC" -eq "$2" ] && printf '%s' "$OUT" | jq -e "$3" >/dev/null 2>&1; then
            ok "$1"
        else
            bad "$1" "rc=$RC (want $2); stdout: $(flat "$OUT")"
        fi
    }

    echo "--- 三箇所の本文を、投稿者を問わず読む ---"
    FAKE_BLOCK_WHERE=reviews
    run_check 123
    want "a block in a review by someone: counted=1, exit 0" 0 "review-evidence counted=1 rejected=0"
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
    want "no block: the verdict line is unchanged" 0 "✅ No blocking issues found."
    FAKE_BLOCK_WHERE=reviews
    FAKE_WITH_BAD_BLOCK=1
    run_check 123
    want "a block with another head is rejected next to a counted one" 0 "review-evidence counted=1 rejected=1"
    want "the rejected line carries both heads" 0 "Reviewed-Head ${OTHER} != PR head ${FAKE_HEAD_SHA}"
    FAKE_WITH_BAD_BLOCK=0
    FAKE_BLOCK_WHERE=none

    echo "--- --evidence をそのまま渡す ---"
    printf '%s\n' "$FAKE_BLOCK" >"$SB/evidence.txt"
    run_check 123 --evidence "$SB/evidence.txt"
    want "--evidence FILE: counted=1, the file is named" 0 "[$SB/evidence.txt:1]"
    run_check 123 --evidence "$SB/evidence.txt" --evidence "$SB/evidence.txt"
    want "--evidence twice: counted=2" 0 "review-evidence counted=2 rejected=0"
    run_check 123 --evidence "$SB/missing.txt"
    want "an unreadable --evidence FILE is reported; the exit code is unchanged" 0 \
        "review-evidence error: cannot read --evidence $SB/missing.txt"

    echo "--- --json ---"
    FAKE_BLOCK_WHERE=reviews
    run_check 123 --json
    want_json "--json: one JSON document on stdout with review_evidence" 0 \
        '.review_evidence.counted == 1 and .review_evidence.rejected == 0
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
    want_json "--json with an unreadable file: review_evidence.error names the path" 0 \
        '.review_evidence.error | contains("cannot read --evidence")'
    run_check '12"x\y' --json
    want_json "--json: a PR number with a quote and a backslash is escaped" 0 '.pr == "12\"x\\y"'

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

    echo "--- usage と /bin/bash ---"
    run_check
    want_err "no PR number: usage on stderr, exit 1, names --evidence" 1 "[--evidence <file>]..."
    run_check 123 --evidence
    want_err "--evidence without a path: exit 1" 1 "--evidence needs a file path"
    if [ -x /bin/bash ]; then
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
    # 使う。どちらを使ったかは結果の行に出す。
    OLD="$SB/check-pr-reviews.before.sh"
    if git -C "$ROOT" show origin/develop:scripts/check-pr-reviews.sh >"$OLD" 2>/dev/null \
        && ! grep -q '^# --- Source 4' "$OLD" && ! cmp -s "$OLD" "$CHECK"; then
        ORIGIN="origin/develop ($(git -C "$ROOT" rev-parse --short origin/develop))"
    else
        ORIGIN="the current script with its Source 4 section removed (origin/develop does not provide the pre-change script here)"
        awk '/^# --- Source 4: /{gone = 1} /^# --- Summary ---/{gone = 0} !gone' "$CHECK" >"$OLD"
    fi
    FAKE_BLOCK_WHERE=reviews
    UNDER_TEST="$OLD"
    run_check 123
    UNDER_TEST="$CHECK"
    if ! bash -n "$OLD" 2>/dev/null; then
        bad "the pre-change script does not parse" "$(flat "$OUT")"
    elif grep -q 'Source 4' "$OLD"; then
        bad "the pre-change script still has Source 4" "the red check would prove nothing"
    elif [ "$RC" -ne 0 ] || ! grep -qF "=== Summary ===" <<<"$OUT"; then
        bad "the pre-change script did not run to its summary on the fake gh" "rc=$RC; stdout: $(flat "$OUT"); stderr: $(flat "$ERR")"
    elif grep -qF "review-evidence counted=" <<<"$OUT"; then
        bad "the pre-change script prints a review-evidence line" "the red check would prove nothing; stdout: $(flat "$OUT")"
    else
        ok "pre-change script ($ORIGIN) runs to its summary and prints no review-evidence line"
    fi
    run_check 123
    want "the same fake gh on the current script: counted=1" 0 "review-evidence counted=1 rejected=0"
fi

# ---------------------------------------------------------------------------------------------
echo ""
echo "=== d. 赤の確かめ（単体）: 規則を 1 つずつ壊すと a が落ちる ==="
# この試験自身を、壊した review_evidence.py に対して走らせ直す。各変異で、指名した検査が
# 落ちることを実測する（落ち方も見る。別の検査が落ちただけでは足りない）。
if [ -n "${IN_MUTANT:-}" ]; then
    : # 巻き返さない
else
    # mutate <name> <exact text in review_evidence.py> <replacement>
    # 置換が 1 箇所でも起きたときだけ 0 を返す。$SB/review_evidence.<name>.py に書き出す。
    mutate() {
        FROM="$2" TO="$3" awk '
            BEGIN { n = 0 }
            {
                while ((i = index($0, ENVIRON["FROM"])) > 0) {
                    $0 = substr($0, 1, i - 1) ENVIRON["TO"] substr($0, i + length(ENVIRON["FROM"]))
                    n++
                }
                print
            }
            END { exit(n > 0 ? 0 : 3) }
        ' "$TOOL" >"$SB/review_evidence.$1.py"
    }
    # red_if <name> <check that must fail> <exact text> <replacement>
    red_if() {
        local name="$1" must_fail="$2" mut="$SB/review_evidence.$1.py"
        if ! mutate "$name" "$3" "$4"; then
            bad "mutation $name could not be applied" "the anchor is not in review_evidence.py; update the mutation"
        elif REVIEW_EVIDENCE_TOOL="$mut" IN_MUTANT=1 bash "$0" >"$SB/mutant.out" 2>&1; then
            bad "mutant $name stays green" "section a does not detect it"
        elif grep -qF "FAIL: ${must_fail}" "$SB/mutant.out"; then
            ok "mutant $name goes red at: ${must_fail}"
        else
            bad "mutant $name goes red, but not at: ${must_fail}" "$(grep '^FAIL:' "$SB/mutant.out" | tr '\n' '|')"
        fi
    }
    red_if same-model "rejected: the author's own model, even with a reason" \
        'if model_name(reviewer).lower() == model_name(author).lower():' 'if False:'
    red_if author-unknown "rejected: Author-Model unknown" \
        'if author.lower() == "unknown":' 'if False:'
    red_if head "rejected: Reviewed-Head is another commit" \
        'if head_seen != head:' 'if False:'
    red_if read-only "rejected: Read-Only is the value of another tool" \
        'if keys["Read-Only"] != READ_ONLY_FOR_TOOL[tool]:' 'if False:'
    red_if vendor-prefix "counted: same vendor, another model, reason given" \
        '("glm", "zhipu"),' '("glx", "zhipu"),'
fi

echo ""
echo "---"
echo "pass=$PASS fail=$FAIL skip=$SKIP"
[ "$FAIL" -eq 0 ]
