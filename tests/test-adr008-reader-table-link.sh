#!/usr/bin/env bash
set -euo pipefail

python3 - "$0" "$@" <<'PY'
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

EXPECTED_VERDICTS = {
    "Codex CLI": "Eligible",
    "OpenCode 2.x": "Eligible",
    "Claude Code": "Eligible",
    "Grok": "Eligible",
    "Cursor": "Ineligible",
}
RULES_VERDICTS = {"可": "Eligible", "不可": "Ineligible"}
ADR = Path("docs/adr/008-second-reader-by-condition.md")
RULES = Path("rules/delegation.md")
ADR_HEADER = "| Tool | Launch method | Eligibility | Version | Observed result |"
RULES_HEADER = "| ツール | 起こし方 | 可否 |"


def reader_rows(document, header, source):
    lines = document.splitlines()
    if lines.count(header) != 1:
        raise ValueError(f"{source}: expected one reader table header")
    first_row = lines.index(header) + 2  # Skip the header and the Markdown separator.
    rows = []
    for line in lines[first_row:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line[1:-1].split("|")]
        if not line.endswith("|") or len(cells) != header.count("|") - 1:
            raise ValueError(f"{source}: malformed reader table row: {line}")
        rows.append(cells[:3])
    return rows


def review_evidence_keys(document, source):
    blocks = re.findall(
        r"^```text\n(Review-Evidence: v1\n[\s\S]*?)^```$", document, re.MULTILINE
    )
    if len(blocks) != 1:
        raise ValueError(f"{source}: expected one Review-Evidence v1 block")
    keys = []
    for line in blocks[0].splitlines():
        key, separator, _ = line.partition(":")
        if not separator or not key:
            raise ValueError(f"{source}: missing Review-Evidence key on {line!r}")
        keys.append(key)
    return keys


def compare(adr_path, rules_path):
    adr = adr_path.read_text(encoding="utf-8")
    rules = rules_path.read_text(encoding="utf-8")
    try:
        adr_rows = reader_rows(adr, ADR_HEADER, ADR)
        rules_rows = reader_rows(rules, RULES_HEADER, RULES)
        if len(adr_rows) != len(rules_rows):
            raise ValueError(f"reader row count differs: ADR={len(adr_rows)}, rules={len(rules_rows)}")
        adr_tools = {tool: (launch, verdict) for tool, launch, verdict in adr_rows}
        rules_tools = {tool: (launch, verdict) for tool, launch, verdict in rules_rows}
        for rows, tools, source in ((adr_rows, adr_tools, ADR), (rules_rows, rules_tools, RULES)):
            if len(rows) != len(tools) or tools.keys() != EXPECTED_VERDICTS.keys():
                raise ValueError(f"{source}: expected one row for each tool: {', '.join(EXPECTED_VERDICTS)}")
        for tool, expected in EXPECTED_VERDICTS.items():
            adr_launch, adr_verdict = adr_tools[tool]
            rules_launch, rules_label = rules_tools[tool]
            if adr_launch != rules_launch:
                raise ValueError(f"{tool}: launch method differs: ADR={adr_launch!r}, rules={rules_launch!r}")
            if adr_verdict != RULES_VERDICTS.get(rules_label):
                raise ValueError(f"{tool}: eligibility differs: ADR={adr_verdict!r}, rules={rules_label!r}")
            if adr_verdict != expected:
                raise ValueError(f"{tool}: expected {expected}, got {adr_verdict} in both tables")

        adr_keys = review_evidence_keys(adr, ADR)
        rules_keys = review_evidence_keys(rules, RULES)
        if adr_keys != rules_keys:
            raise ValueError(f"Review-Evidence keys differ: ADR={adr_keys!r}, rules={rules_keys!r}")
    except ValueError as error:
        print(f"FAIL: {error}")
        return 1
    print("PASS: ADR-008 and delegation rules agree on five reader rows and Review-Evidence key order")
    return 0


def mutate_once(document, pattern, replacement):
    mutated, changed = re.subn(pattern, replacement, document, flags=re.MULTILINE)
    if changed != 1 or mutated == document:
        sys.exit(f"FAIL: expected one mutation for {pattern!r}, found {changed}")
    return mutated


def assert_rejected(script, fixture, label, adr, rules, expected):
    adr_copy = fixture / ADR.name
    rules_copy = fixture / RULES.name
    adr_copy.write_text(adr, encoding="utf-8")
    rules_copy.write_text(rules, encoding="utf-8")
    result = subprocess.run(
        ["bash", str(script), "--compare", str(adr_copy), str(rules_copy)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 1 or not result.stdout.startswith(f"FAIL: {expected}"):
        sys.exit(
            f"FAIL: {label}: expected {expected!r} with exit 1, "
            f"got exit {result.returncode}, stdout={result.stdout!r}, stderr={result.stderr!r}"
        )
    print(f"PASS: {label} was rejected with exit 1")


script = Path(sys.argv[1]).resolve()
root = script.parent.parent
if len(sys.argv) == 5 and sys.argv[2] == "--compare":
    sys.exit(compare(Path(sys.argv[3]), Path(sys.argv[4])))
if len(sys.argv) != 2:
    sys.exit("usage: test-adr008-reader-table-link.sh [--compare ADR RULES]")

adr_path = root / ADR
rules_path = root / RULES
if compare(adr_path, rules_path) != 0:
    sys.exit(1)

adr = adr_path.read_text(encoding="utf-8")
rules = rules_path.read_text(encoding="utf-8")
rules_cursor_eligible = mutate_once(rules, r"^(\| Cursor \|[^|\n]*\| )不可( \|)$", r"\g<1>可\2")
adr_cursor_eligible = mutate_once(adr, r"^(\| Cursor \|[^|\n]*\| )Ineligible( \|)", r"\g<1>Eligible\2")
rules_changed_launch = mutate_once(
    rules, r"^(\| Codex CLI \| )[^|\n]+", r"\g<1>different read-only launch "
)
rules_extra_row = mutate_once(
    rules, r"^(\| Cursor \|[^\n]*)$", r"\1\n| Example CLI | Example read-only launch | 可 |"
)
rules_reordered_evidence = mutate_once(
    rules, r"^(Reviewed-Head: [^\n]*)\n(Reviewed-At: [^\n]*)$", r"\2\n\1"
)

# Keep the mutation fixtures inside the worktree and clean them up on exit.
with TemporaryDirectory(dir=script.parent, prefix=".adr008-reader-table-") as temporary:
    fixture = Path(temporary)
    assert_rejected(
        script, fixture, "one-sided launch change", adr, rules_changed_launch,
        "Codex CLI: launch method differs",
    )
    assert_rejected(
        script, fixture, "one-sided sixth row", adr, rules_extra_row,
        "reader row count differs: ADR=5, rules=6",
    )
    assert_rejected(
        script, fixture, "one-sided Cursor eligibility change", adr, rules_cursor_eligible,
        "Cursor: eligibility differs",
    )
    assert_rejected(
        script, fixture, "two-sided Cursor eligibility change", adr_cursor_eligible, rules_cursor_eligible,
        "Cursor: expected Ineligible, got Eligible in both tables",
    )
    assert_rejected(
        script, fixture, "one-sided evidence key reorder", adr, rules_reordered_evidence,
        "Review-Evidence keys differ",
    )
PY
