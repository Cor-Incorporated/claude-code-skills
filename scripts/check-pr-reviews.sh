#!/bin/bash
# check-pr-reviews.sh — Check ALL claude-review sources for a PR
# Sources: (1) review bodies, (2) inline comments, (3) issue comments, (4) Review-Evidence v1 blocks
# Usage: bash check-pr-reviews.sh <pr-number> [--latest-only] [--json] [--evidence <file>]... [--require-evidence]
#
# Source 4 counts Review-Evidence v1 blocks whoever posted them; lib/review_evidence.py next to
# this script decides which block counts. --evidence <file> adds a local file that holds blocks.
# --json prints one JSON object on stdout and the usual lines on stderr.
# Counted critical, high, and medium findings contribute to MUST FIX (exit 1).
# A stale review takes precedence (exit 2), followed by MUST FIX (exit 1).
# --require-evidence adds exit 3 for missing or incomplete evidence.
# An unreadable --evidence file is rejected, leaving other sources counted. It makes the evidence incomplete
# and returns exit 2 if none of the verdicts above apply.
# An --evidence flag without a file path is an input error (exit 2).
set -euo pipefail

PR_NUMBER="${1:-}"
LATEST_ONLY=false
JSON_OUTPUT=false
REQUIRE_EVIDENCE=false
EVIDENCE_FILES=()
EVIDENCE_OUTPUT_FD=1
USAGE="Usage: check-pr-reviews.sh <pr-number> [--latest-only] [--json] [--evidence <file>]... [--require-evidence]"

# Parse flags
shift || true
while [ $# -gt 0 ]; do
    case "$1" in
        --latest-only) LATEST_ONLY=true ;;
        --json) JSON_OUTPUT=true ;;
        --require-evidence) REQUIRE_EVIDENCE=true ;;
        --evidence)
            if [[ $# -lt 2 || -z $2 || $2 == --* ]]; then
                echo "${USAGE}" >&2
                echo "ERROR: --evidence needs a file path" >&2
                exit 2
            fi
            EVIDENCE_FILES+=("$2")
            shift
            ;;
    esac
    shift
done

if [ -z "$PR_NUMBER" ]; then
    echo "${USAGE}" >&2
    exit 1
fi

if $JSON_OUTPUT; then
    # --json: the document goes to the caller's stdout (fd 3) and every usual line to stderr.
    exec 3>&1 1>&2
    EVIDENCE_OUTPUT_FD=3
fi

# Auto-detect repo from git remote
REPO=$(gh repo view --json nameWithOwner -q '.nameWithOwner' 2>/dev/null || echo "")
if [ -z "$REPO" ]; then
    echo "ERROR: Could not detect repo. Run from a git repo with gh configured." >&2
    exit 1
fi

# Get latest push timestamp and commit
# HEAD_SHA is the whole head commit, which Review-Evidence blocks compare in full; the display keeps 7.
HEAD_SHA=$(gh pr view "$PR_NUMBER" --json headRefOid -q '.headRefOid' 2>/dev/null) || HEAD_SHA=""
LATEST_SHA="${HEAD_SHA:0:7}"
LATEST_PUSH_TIME=$(gh pr view "$PR_NUMBER" --json updatedAt -q '.updatedAt' 2>/dev/null || echo "")

echo "=== PR #${PR_NUMBER} Review Check (repo: ${REPO}) ==="
echo "Latest commit: ${LATEST_SHA}"
echo "Latest push:   ${LATEST_PUSH_TIME}"
echo ""

MUST_FIX=0
SHOULD_FIX=0
TOTAL_COMMENTS=0
STALE_WARNING=""
EVIDENCE_COUNTED=0
EVIDENCE_INCOMPLETE=1
EVIDENCE_MUST_FIX=0
EVIDENCE_FILE_ERROR=0

# Keep the legacy severity patterns, but only apply them outside evidence blocks.
strip_review_evidence() {
    awk '
        function outside_block(line) {
            if (line ~ /^[ \t]*Review-Evidence[ \t]*:[ \t]*v1[ \t]*$/) {
                in_block = 1
                return 0
            }
            if (in_block && line ~ /^[ \t]*(Reviewer-Tool|Reviewer-Model|Author-Model|Reviewed-Head|Reviewed-At|Read-Only|Findings|Same-Vendor-Reason)[ \t]*:/) {
                return 0
            }
            in_block = 0
            return 1
        }
        {
            sub(/\r$/, "")
            count = split($0 "\r", lines, /\r/)
            for (i = 1; i < count; i++) {
                if (outside_block(lines[i])) print lines[i]
            }
        }
    '
}

# --- Source 1: Review bodies (gh api /pulls/{pr}/reviews) ---
echo "--- Source 1: Review Bodies ---"
if $LATEST_ONLY && [ -n "$LATEST_PUSH_TIME" ]; then
    # Only count reviews submitted after the latest push
    REVIEW_BODIES=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/reviews" \
        --jq "[.[] | select(.user.login == \"claude[bot]\" and .body != \"\" and .submitted_at > \"${LATEST_PUSH_TIME}\")] | length" 2>/dev/null || echo "0")
    ALL_REVIEW_BODIES=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/reviews" \
        --jq '[.[] | select(.user.login == "claude[bot]" and .body != "")] | length' 2>/dev/null || echo "0")
    echo "  Found ${REVIEW_BODIES} review(s) after latest push (${ALL_REVIEW_BODIES} total)"
else
    REVIEW_BODIES=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/reviews" \
        --jq '[.[] | select(.user.login == "claude[bot]" and .body != "")] | length' 2>/dev/null || echo "0")
    echo "  Found ${REVIEW_BODIES} review(s) with body text"
fi

if [ "$REVIEW_BODIES" -gt 0 ]; then
    if $LATEST_ONLY && [ -n "$LATEST_PUSH_TIME" ]; then
        LATEST_REVIEW=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/reviews" \
            --jq "[.[] | select(.user.login == \"claude[bot]\" and .body != \"\" and .submitted_at > \"${LATEST_PUSH_TIME}\")] | last | .body" 2>/dev/null || echo "")
    else
        LATEST_REVIEW=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/reviews" \
            --jq '[.[] | select(.user.login == "claude[bot]" and .body != "")] | last | .body' 2>/dev/null || echo "")
    fi
    if [ -n "$LATEST_REVIEW" ]; then
        REVIEW_TEXT=$(printf '%s\n' "$LATEST_REVIEW" | strip_review_evidence)
        BODY_MUST=$(printf '%s\n' "$REVIEW_TEXT" | grep -ciE "must fix|bug:|critical" || true)
        BODY_SHOULD=$(printf '%s\n' "$REVIEW_TEXT" | grep -ciE "should fix|recommend" || true)
        MUST_FIX=$((MUST_FIX + BODY_MUST))
        SHOULD_FIX=$((SHOULD_FIX + BODY_SHOULD))
    fi
else
    echo "  No review bodies found"
fi

# --- Source 2: Inline review comments (gh api /pulls/{pr}/comments) ---
echo ""
echo "--- Source 2: Inline Comments ---"
if $LATEST_ONLY; then
    INLINE_COUNT=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/comments" \
        --jq "[.[] | select(.user.login == \"claude[bot]\" and (.commit_id | startswith(\"${LATEST_SHA}\")))] | length" 2>/dev/null || echo "0")
    ALL_INLINE=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/comments" \
        --jq '[.[] | select(.user.login == "claude[bot]")] | length' 2>/dev/null || echo "0")
    echo "  Found ${INLINE_COUNT} inline comment(s) on latest commit (${ALL_INLINE} total)"
else
    INLINE_COUNT=$(gh api "repos/${REPO}/pulls/${PR_NUMBER}/comments" \
        --jq '[.[] | select(.user.login == "claude[bot]")] | length' 2>/dev/null || echo "0")
    echo "  Found ${INLINE_COUNT} inline comment(s) total"
fi
TOTAL_COMMENTS=$((TOTAL_COMMENTS + INLINE_COUNT))

# --- Source 3: Issue comments / review summaries (gh api /issues/{pr}/comments) ---
echo ""
echo "--- Source 3: Issue Comments (Review Summaries) ---"

if $LATEST_ONLY && [ -n "$LATEST_PUSH_TIME" ]; then
    # Only count issue comments posted after the latest push
    ISSUE_COMMENTS=$(gh api "repos/${REPO}/issues/${PR_NUMBER}/comments" \
        --jq "[.[] | select(.user.login == \"claude[bot]\" and .created_at > \"${LATEST_PUSH_TIME}\")] | length" 2>/dev/null || echo "0")
    ALL_ISSUE_COMMENTS=$(gh api "repos/${REPO}/issues/${PR_NUMBER}/comments" \
        --jq '[.[] | select(.user.login == "claude[bot]")] | length' 2>/dev/null || echo "0")
    echo "  Found ${ISSUE_COMMENTS} issue comment(s) after latest push (${ALL_ISSUE_COMMENTS} total)"

    if [ "$ISSUE_COMMENTS" -eq 0 ] && [ "$ALL_ISSUE_COMMENTS" -gt 0 ]; then
        # Check if latest review is stale (before latest push)
        LATEST_COMMENT_TIME=$(gh api "repos/${REPO}/issues/${PR_NUMBER}/comments" \
            --jq '[.[] | select(.user.login == "claude[bot]")] | last | .created_at' 2>/dev/null || echo "")
        if [ -n "$LATEST_COMMENT_TIME" ] && [ "$LATEST_COMMENT_TIME" \< "$LATEST_PUSH_TIME" ]; then
            STALE_WARNING="⏳ Latest review summary (${LATEST_COMMENT_TIME}) is OLDER than latest push (${LATEST_PUSH_TIME}). Review may still be pending."
            echo "  ${STALE_WARNING}"
        fi
    fi
else
    ISSUE_COMMENTS=$(gh api "repos/${REPO}/issues/${PR_NUMBER}/comments" \
        --jq '[.[] | select(.user.login == "claude[bot]")] | length' 2>/dev/null || echo "0")
    echo "  Found ${ISSUE_COMMENTS} issue comment(s) from claude[bot]"
fi

if [ "$ISSUE_COMMENTS" -gt 0 ]; then
    if $LATEST_ONLY && [ -n "$LATEST_PUSH_TIME" ]; then
        LATEST_ISSUE_COMMENT=$(gh api "repos/${REPO}/issues/${PR_NUMBER}/comments" \
            --jq "[.[] | select(.user.login == \"claude[bot]\" and .created_at > \"${LATEST_PUSH_TIME}\")] | last | .body" 2>/dev/null || echo "")
    else
        LATEST_ISSUE_COMMENT=$(gh api "repos/${REPO}/issues/${PR_NUMBER}/comments" \
            --jq '[.[] | select(.user.login == "claude[bot]")] | last | .body' 2>/dev/null || echo "")
    fi
    if [ -n "$LATEST_ISSUE_COMMENT" ] && [ "$LATEST_ISSUE_COMMENT" != "null" ]; then
        ISSUE_TEXT=$(printf '%s\n' "$LATEST_ISSUE_COMMENT" | strip_review_evidence)
        IC_MUST=$(printf '%s\n' "$ISSUE_TEXT" | grep -ciE "must fix|🔴|bug:" || true)
        IC_SHOULD=$(printf '%s\n' "$ISSUE_TEXT" | grep -ciE "should fix|🟠|recommend" || true)
        IC_OBS=$(printf '%s\n' "$ISSUE_TEXT" | grep -ciE "observation|🟡|minor|nit" || true)
        MUST_FIX=$((MUST_FIX + IC_MUST))
        SHOULD_FIX=$((SHOULD_FIX + IC_SHOULD))
        echo "  Latest summary: MUST_FIX=${IC_MUST}, SHOULD_FIX=${IC_SHOULD}, OBSERVATIONS=${IC_OBS}"
    fi
fi

# --- Source 4: Review-Evidence v1 blocks, whoever posted them ---
# The Reviewed-Head inside each block decides freshness (another head is rejected), so
# --latest-only adds no time filter here. Each post is one element in the JSON array.
echo ""
echo "--- Source 4: Review-Evidence ---"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EVIDENCE_PY="$SCRIPT_DIR/lib/review_evidence.py"
EVIDENCE_ERROR=""
EVIDENCE_RC=0
EVIDENCE_RESULT=""
note_evidence_error() {
    printf 'review-evidence: %s\n' "$1" >&2
    EVIDENCE_ERROR="${EVIDENCE_ERROR:+$EVIDENCE_ERROR; }$1"
}

if [[ ! $HEAD_SHA =~ ^[0123456789abcdef]{40}$ ]]; then
    note_evidence_error "PR head ${HEAD_SHA} is not 40 lowercase hex characters"
elif ! command -v python3 >/dev/null 2>&1 || [ ! -f "$EVIDENCE_PY" ]; then
    note_evidence_error "python3 or lib/review_evidence.py is missing next to this script"
elif ! command -v jq >/dev/null 2>&1; then
    note_evidence_error "jq is required to combine the fetched review bodies"
elif ! EVIDENCE_DIR=$(mktemp -d); then
    note_evidence_error "could not create a temporary directory"
else
    trap 'rm -rf -- "$EVIDENCE_DIR"' EXIT
    # Stage each endpoint independently so a failed page cannot spoil the others.
    PAGE_FILES=(/dev/null)
    for endpoint in "pulls/${PR_NUMBER}/reviews" "pulls/${PR_NUMBER}/comments" "issues/${PR_NUMBER}/comments"; do
        PAGE_FILE="$EVIDENCE_DIR/pages-${#PAGE_FILES[@]}.json"
        if gh api "repos/${REPO}/${endpoint}" --paginate \
            --jq '[.[] | .body // ""]' >"$PAGE_FILE" 2>/dev/null; then
            PAGE_FILES+=("$PAGE_FILE")
        else
            note_evidence_error "fetch failed: ${endpoint} (exit $?)"
        fi
    done

    BODIES_FILE="$EVIDENCE_DIR/bodies.json"
    if jq -cs 'add // []' "${PAGE_FILES[@]}" >"$BODIES_FILE"; then
        EVIDENCE_ARGS=(--head "$HEAD_SHA" --bodies-json "$BODIES_FILE")
        for f in ${EVIDENCE_FILES[@]+"${EVIDENCE_FILES[@]}"}; do
            EVIDENCE_ARGS+=(--evidence "$f")
        done
        EVIDENCE_RESULT="$EVIDENCE_DIR/result.json"
        python3 -I "$EVIDENCE_PY" "${EVIDENCE_ARGS[@]}" --json </dev/null >"$EVIDENCE_RESULT" 2>/dev/null || EVIDENCE_RC=$?
        case "$EVIDENCE_RC" in
            0|2|3) ;; # Success, an input error with a JSON report, or no counted blocks.
            *)
                note_evidence_error "lib/review_evidence.py exited ${EVIDENCE_RC}"
                EVIDENCE_RESULT=""
                ;;
        esac
    else
        note_evidence_error "could not combine the fetched review bodies"
    fi
fi

STALE=false
if [ -n "$STALE_WARNING" ]; then STALE=true; fi
format_evidence() {
    python3 -I -c '
import json, sys

mode, path, code, error, *fields = sys.argv[1:]
result = {"counted": 0, "rejected": 0, "blocks": []}
if path:
    try:
        with open(path, encoding="utf-8") as stream:
            report = json.load(stream)
        if not isinstance(report, dict) or (code == "2" and not report.get("error")):
            raise ValueError
        result = report
    except (OSError, ValueError):
        result["error"] = "lib/review_evidence.py gave no JSON result (exit %s)" % code

if result.get("error"):
    print("review-evidence: " + result["error"], file=sys.stderr)
    error = "; ".join(filter(None, (error, result["error"])))
if error:
    result["error"] = error

counted = result["counted"] or 0
findings = result.get("findings_total", {})
blocking_findings = sum(findings.get(severity, 0) for severity in ("critical", "high", "medium"))
# Only a partial helper report marks an unreadable --evidence file as incomplete.
file_error = code == "2" and result.get("incomplete") is True
# Send the summary fields to Bash before the report it will publish.
print(counted, int(bool(error)), blocking_findings, int(file_error))

if mode == "true":
    doc = dict(field.split("=", 1) for field in fields)
    for key in ("must_fix", "should_fix", "inline", "summaries"):
        doc[key] = int(doc[key])
    doc["must_fix"] += blocking_findings
    for key in ("latest_only", "stale"):
        doc[key] = doc[key] == "true"
    result["incomplete"] = bool(error)
    doc["review_evidence"] = result
    print(json.dumps(doc, indent=2, sort_keys=True))
else:
    for block in result["blocks"]:
        location = block["source"]
        if block["line"] is not None:
            location += ":%d" % block["line"]
        print("  %s: %s [%s]" % (block["decision"], block["reason"], location))
    print("  review-evidence counted=%d rejected=%d%s" % (
        counted, result["rejected"] or 0, " incomplete=1" if error else ""))
' "$JSON_OUTPUT" "$EVIDENCE_RESULT" "$EVIDENCE_RC" "$EVIDENCE_ERROR" \
        "pr=$PR_NUMBER" "repo=$REPO" "head=$LATEST_SHA" "head_sha=$HEAD_SHA" \
        "latest_push=$LATEST_PUSH_TIME" "latest_only=$LATEST_ONLY" "must_fix=$MUST_FIX" \
        "should_fix=$SHOULD_FIX" "inline=$INLINE_COUNT" "summaries=$ISSUE_COMMENTS" \
        "stale=$STALE"
}

FORMAT_RC=0
if command -v python3 >/dev/null 2>&1; then
    FORMAT_ERROR="could not format the evidence result"
    FALLBACK_EVIDENCE_ERROR="$FORMAT_ERROR"
    if FORMATTED_EVIDENCE=$(format_evidence) &&
        printf '%s\n' "${FORMATTED_EVIDENCE#*$'\n'}" >&"$EVIDENCE_OUTPUT_FD"; then
        read -r EVIDENCE_COUNTED EVIDENCE_INCOMPLETE EVIDENCE_MUST_FIX EVIDENCE_FILE_ERROR <<<"${FORMATTED_EVIDENCE%%$'\n'*}"
        MUST_FIX=$((MUST_FIX + EVIDENCE_MUST_FIX))
    else
        FORMAT_RC=$?
    fi
    [ "$FORMAT_RC" -eq 0 ] || note_evidence_error "could not format the evidence result"
else
    FORMAT_ERROR="python3 is required for --json"
    FALLBACK_EVIDENCE_ERROR="python3 is missing"
    FORMAT_RC=1
fi

if [ "$FORMAT_RC" -ne 0 ] && $JSON_OUTPUT; then
    if ! jq -n --arg pr "$PR_NUMBER" --arg repo "$REPO" --arg head "$LATEST_SHA" \
        --arg head_sha "$HEAD_SHA" --arg latest_push "$LATEST_PUSH_TIME" \
        --argjson latest_only "$LATEST_ONLY" --argjson stale "$STALE" \
        --argjson must_fix "$MUST_FIX" --argjson should_fix "$SHOULD_FIX" \
        --argjson inline "$INLINE_COUNT" --argjson summaries "$ISSUE_COMMENTS" \
        --arg format_error "$FORMAT_ERROR" --arg error "$EVIDENCE_ERROR" '
        {$pr, $repo, $head, $head_sha, $latest_push, $latest_only, $stale,
         $must_fix, $should_fix, $inline, $summaries, error: $format_error,
         review_evidence: {counted: 0, rejected: 0, blocks: [], incomplete: true, $error}}
        ' >&3; then
        printf '{"error":"%s","review_evidence":{"error":"%s","counted":0,"rejected":0,"blocks":[],"incomplete":true}}\n' \
            "$FORMAT_ERROR" "$FALLBACK_EVIDENCE_ERROR" >&3
    fi
elif [ "$FORMAT_RC" -ne 0 ]; then
    printf '  review-evidence counted=0 rejected=0 incomplete=1\n'
fi

# --- Summary ---
echo ""
echo "=== Summary ==="
echo "  MUST FIX:   ${MUST_FIX}"
if [ "$EVIDENCE_MUST_FIX" -gt 0 ]; then
    echo "  review-evidence findings: ${EVIDENCE_MUST_FIX} added to MUST FIX"
fi
echo "  SHOULD FIX: ${SHOULD_FIX}"
echo "  Inline:     ${INLINE_COUNT}"
echo "  Summaries:  ${ISSUE_COMMENTS}"
if [ -n "$STALE_WARNING" ]; then
    echo "  WARNING:    ${STALE_WARNING}"
fi

REVIEW_EXIT=0
echo ""
if [ -n "$STALE_WARNING" ]; then
    echo "⏳ Review still pending — wait for claude-review to post new comments."
    REVIEW_EXIT=2
elif [ "$MUST_FIX" -gt 0 ]; then
    echo "❌ MUST FIX items remain. Review is NOT LGTM."
    REVIEW_EXIT=1
elif [ "$SHOULD_FIX" -gt 0 ]; then
    echo "⚠️  SHOULD FIX items remain. Consider addressing before merge."
elif [ "$EVIDENCE_FILE_ERROR" -eq 0 ]; then
    echo "✅ No blocking issues found."
fi

EVIDENCE_VERDICT=""
if [ "$EVIDENCE_COUNTED" -eq 0 ]; then
    EVIDENCE_VERDICT="No second-reader evidence counted"
fi
if [ "$EVIDENCE_INCOMPLETE" -eq 1 ]; then
    EVIDENCE_VERDICT="${EVIDENCE_VERDICT:+$EVIDENCE_VERDICT. }Second-reader evidence incomplete"
fi
if [ -n "$EVIDENCE_VERDICT" ]; then
    printf '%s\n' "$EVIDENCE_VERDICT"
    if [ "$REVIEW_EXIT" -eq 0 ]; then
        if $REQUIRE_EVIDENCE; then
            REVIEW_EXIT=3
        elif [ "$EVIDENCE_FILE_ERROR" -eq 1 ]; then
            REVIEW_EXIT=2
        fi
    fi
fi
exit "$REVIEW_EXIT"
