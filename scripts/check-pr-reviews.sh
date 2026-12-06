#!/bin/bash
# check-pr-reviews.sh — Check ALL claude-review sources for a PR
# Sources: (1) review bodies, (2) inline comments, (3) issue comments, (4) Review-Evidence v1 blocks
# Usage: bash check-pr-reviews.sh <pr-number> [--latest-only] [--json] [--evidence <file>]...
#
# Source 4 counts Review-Evidence v1 blocks whoever posted them; lib/review_evidence.py next to
# this script decides which block counts. --evidence <file> adds a local file that holds blocks.
# --json prints one JSON object on stdout and the usual lines on stderr.
# Source 4 never changes the exit code: 1 is still MUST FIX, 2 is still a stale review.
set -euo pipefail

PR_NUMBER="${1:-}"
LATEST_ONLY=false
JSON_OUTPUT=false
EVIDENCE_FILES=()
USAGE="Usage: check-pr-reviews.sh <pr-number> [--latest-only] [--json] [--evidence <file>]..."

# Parse flags
shift || true
while [ $# -gt 0 ]; do
    case "$1" in
        --latest-only) LATEST_ONLY=true ;;
        --json) JSON_OUTPUT=true ;;
        --evidence)
            if [ $# -lt 2 ]; then
                echo "${USAGE}" >&2
                echo "ERROR: --evidence needs a file path" >&2
                exit 1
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
fi

# Auto-detect repo from git remote
REPO=$(gh repo view --json nameWithOwner -q '.nameWithOwner' 2>/dev/null || echo "")
if [ -z "$REPO" ]; then
    echo "ERROR: Could not detect repo. Run from a git repo with gh configured." >&2
    exit 1
fi

# Get latest push timestamp and commit
# HEAD_SHA is the whole head commit, which Review-Evidence blocks compare in full; the display keeps 7.
HEAD_SHA=$(gh pr view "$PR_NUMBER" --json headRefOid -q '.headRefOid' 2>/dev/null | head -c 40)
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
        BODY_MUST=$(echo "$LATEST_REVIEW" | grep -ciE "must fix|bug:|critical" || true)
        BODY_SHOULD=$(echo "$LATEST_REVIEW" | grep -ciE "should fix|recommend" || true)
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
        IC_MUST=$(echo "$LATEST_ISSUE_COMMENT" | grep -ciE "must fix|🔴|bug:" || true)
        IC_SHOULD=$(echo "$LATEST_ISSUE_COMMENT" | grep -ciE "should fix|🟠|recommend" || true)
        IC_OBS=$(echo "$LATEST_ISSUE_COMMENT" | grep -ciE "observation|🟡|minor|nit" || true)
        MUST_FIX=$((MUST_FIX + IC_MUST))
        SHOULD_FIX=$((SHOULD_FIX + IC_SHOULD))
        echo "  Latest summary: MUST_FIX=${IC_MUST}, SHOULD_FIX=${IC_SHOULD}, OBSERVATIONS=${IC_OBS}"
    fi
fi

# --- Source 4: Review-Evidence v1 blocks, whoever posted them ---
# The Reviewed-Head inside each block decides freshness (another head is rejected), so
# --latest-only adds no time filter here. Bodies are joined with a blank line so that
# no block spans two comments.
echo ""
echo "--- Source 4: Review-Evidence ---"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EVIDENCE_PY="$SCRIPT_DIR/lib/review_evidence.py"
EVIDENCE_ARGS=(--head "$HEAD_SHA")
for f in ${EVIDENCE_FILES[@]+"${EVIDENCE_FILES[@]}"}; do
    EVIDENCE_ARGS+=(--evidence "$f")
done
EVIDENCE_TEXT=""
for endpoint in "pulls/${PR_NUMBER}/reviews" "pulls/${PR_NUMBER}/comments" "issues/${PR_NUMBER}/comments"; do
    EVIDENCE_PART=$(gh api "repos/${REPO}/${endpoint}" \
        --jq '[.[] | .body // ""] | join("\n\n")' 2>/dev/null || echo "")
    EVIDENCE_TEXT="${EVIDENCE_TEXT}
${EVIDENCE_PART}"
done
EVIDENCE_RC=0
EVIDENCE_JSON=""
if ! command -v python3 >/dev/null 2>&1 || [ ! -f "$EVIDENCE_PY" ]; then
    EVIDENCE_MISSING="python3 or lib/review_evidence.py is missing next to this script"
    echo "  ERROR: ${EVIDENCE_MISSING}; Review-Evidence blocks were not counted"
    EVIDENCE_JSON="{\"error\": \"${EVIDENCE_MISSING}; Review-Evidence blocks were not counted\"}"
elif $JSON_OUTPUT; then
    EVIDENCE_JSON=$(printf '%s\n' "$EVIDENCE_TEXT" | python3 -I "$EVIDENCE_PY" "${EVIDENCE_ARGS[@]}" --json) || EVIDENCE_RC=$?
else
    printf '%s\n' "$EVIDENCE_TEXT" | python3 -I "$EVIDENCE_PY" "${EVIDENCE_ARGS[@]}" 2>&1 | sed 's/^/  /' || EVIDENCE_RC=$?
fi

# --- Summary ---
echo ""
echo "=== Summary ==="
echo "  MUST FIX:   ${MUST_FIX}"
echo "  SHOULD FIX: ${SHOULD_FIX}"
echo "  Inline:     ${INLINE_COUNT}"
echo "  Summaries:  ${ISSUE_COMMENTS}"
if [ -n "$STALE_WARNING" ]; then
    echo "  WARNING:    ${STALE_WARNING}"
fi

if $JSON_OUTPUT; then
    # One JSON object on the caller's stdout: the numbers of the summary and the Source 4 result.
    if command -v python3 >/dev/null 2>&1; then
        python3 -I -c '
import json, sys
doc = {}
for pair in sys.argv[1:]:
    key, value = pair.split("=", 1)
    doc[key] = value
for key in ("must_fix", "should_fix", "inline", "summaries"):
    doc[key] = int(doc[key])
for key in ("latest_only", "stale"):
    doc[key] = doc[key] == "true"
try:
    doc["review_evidence"] = json.loads(doc["review_evidence"])
except ValueError:
    doc["review_evidence"] = {"error": "review_evidence.py gave no JSON result (exit %s)" % doc["evidence_rc"]}
doc.pop("evidence_rc", None)
print(json.dumps(doc, indent=2, sort_keys=True))
' \
            "pr=$PR_NUMBER" "repo=$REPO" "head=$LATEST_SHA" "head_sha=$HEAD_SHA" \
            "latest_push=$LATEST_PUSH_TIME" "latest_only=$LATEST_ONLY" "must_fix=$MUST_FIX" \
            "should_fix=$SHOULD_FIX" "inline=$INLINE_COUNT" "summaries=$ISSUE_COMMENTS" \
            "stale=$([ -n "$STALE_WARNING" ] && echo true || echo false)" \
            "evidence_rc=$EVIDENCE_RC" "review_evidence=$EVIDENCE_JSON" >&3
    else
        printf '{"error": "python3 is required for --json", "review_evidence": %s}\n' "$EVIDENCE_JSON" >&3
    fi
fi

if [ -n "$STALE_WARNING" ]; then
    echo ""
    echo "⏳ Review still pending — wait for claude-review to post new comments."
    exit 2
elif [ "$MUST_FIX" -gt 0 ]; then
    echo ""
    echo "❌ MUST FIX items remain. Review is NOT LGTM."
    exit 1
elif [ "$SHOULD_FIX" -gt 0 ]; then
    echo ""
    echo "⚠️  SHOULD FIX items remain. Consider addressing before merge."
    exit 0
else
    echo ""
    echo "✅ No blocking issues found."
    exit 0
fi
