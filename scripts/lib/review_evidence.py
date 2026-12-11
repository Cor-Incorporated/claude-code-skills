#!/usr/bin/env python3
"""Count Review-Evidence v1 blocks that are a review by another vendor or model.

    python3 -I review_evidence.py --head <40 lowercase hex> [--evidence FILE]...
        [--bodies-json FILE] [--json] [< text]

Stdin and each --evidence FILE are each one comment. Each JSON array entry from
--bodies-json FILE is another comment, either a string or an object with string
source and body fields. Blocks never span comments. Both options accept only
regular files, up to 1 MiB for --evidence and 16 MiB for --bodies-json. Nothing is fetched.
An --evidence file counts only if a --bodies-json comment has a Review-Evidence-Id
line matching the SHA-256 of the entire file. An unreadable --evidence file is
rejected and makes the result incomplete (exit 2); other sources are still evaluated.
A block starts at a line whose key is ``Review-Evidence`` and is that line plus the
consecutive lines whose key is one of ``KEYS``. A blank line, a line with any other
key, or the end of the text ends it. Every block prints one line, ``counted:`` or
``rejected:`` with the reason and where the block was found. Counted blocks show
their findings, followed by findings totals and ``review-evidence counted=<n> rejected=<m>``.

A block counts when all of these hold:
  - all eight mandatory keys are present and not empty
    (Same-Vendor-Reason is optional)
  - Reviewed-Head is 40 lowercase hex characters and equals --head exactly
  - Reviewer-Tool is codex, opencode, claude-code or grok and Read-Only is the value
    of that tool
  - Findings has one count each for critical, high, medium, and low. Counts are
    nonnegative decimal integers of at most nine digits, without leading zeros.
  - Model names contain no whitespace or Unicode format characters (Cf) after
    removing the provider prefix.
    Vendor detection and model comparison use casefold on the resulting names.
  - Author-Model human counts with any reviewer vendor, including unknown.
    For a model author, both vendors must be known. Different vendors count.
    同じ vendor の別 model への fallback は、Claude Code の subagent 以外の起こし方で。
    A same-vendor fallback requires different models and a non-empty
    Same-Vendor-Reason, and uses a Reviewer-Tool other than claude-code.

Reviewed-At is checked for presence only. Blocks with the same Reviewer-Model,
Reviewed-Head, Reviewed-At and findings count only once across all sources.

Exit codes: 0 at least one block counted, 2 bad input, 3 no block counted.
"""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata

MANDATORY_KEYS = (
    "Review-Evidence",
    "Reviewer-Tool",
    "Reviewer-Model",
    "Author-Model",
    "Reviewed-Head",
    "Reviewed-At",
    "Read-Only",
    "Findings",
)
OPTIONAL_KEYS = ("Same-Vendor-Reason",)
KEYS = frozenset(MANDATORY_KEYS + OPTIONAL_KEYS)
START_KEY = "Review-Evidence"
VERSION = "v1"
READ_ONLY_FOR_TOOL = {
    "codex": "codex-sandbox=read-only",
    "opencode": "opencode-agent=review",
    "claude-code": "claude-tools=Read,Grep,Glob",
    "grok": "grok-sandbox=read-only",
}
VENDORS = (
    ("glm", "zhipu"),
    ("gpt", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("codex", "openai"),
    ("claude", "anthropic"),
    ("grok", "xai"),
    ("qwen", "alibaba"),
    ("gemma", "google"),
    ("gemini", "google"),
    ("deepseek", "deepseek"),
)
HEAD_SHA = re.compile(r"[0-9a-f]{40}")
KEY_LINE = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9-]*)[ \t]*:[ \t]*(.*?)[ \t]*")
LINE_BREAK = re.compile(r"\r\n?|\n")
EVIDENCE_ID_LINE = re.compile(r"[ \t]*Review-Evidence-Id[ \t]*:[ \t]*([0-9a-f]{64})[ \t]*")
FINDING_KEYS = ("critical", "high", "medium", "low")
FINDING = re.compile(r"(critical|high|medium|low)=(0|[1-9][0-9]{0,8})")
DISPLAY_ESCAPES = {code: r"\x%02x" % code for code in (*range(32), *range(127, 160))}
DISPLAY_ESCAPES.update({0x2028: r"\u2028", 0x2029: r"\u2029"})
SHOW_LIMIT = 60
EVIDENCE_LIMIT = 1 << 20
BODIES_LIMIT = 16 << 20


class InputError(Exception):
    """The caller's input is wrong: exit 2."""

    def __init__(self, message, *, refused_path=None):
        super().__init__(message)
        self.refused_path = refused_path


class ArgumentParser(argparse.ArgumentParser):
    """Keep observed arguments safe to display in command-line diagnostics."""

    def error(self, message):
        super().error(message.translate(DISPLAY_ESCAPES))


def show(value):
    """Display a short value on a single line in a reason."""
    value = str(value)
    if len(value) > SHOW_LIMIT:
        value = value[:SHOW_LIMIT] + "..."
    return value.translate(DISPLAY_ESCAPES)


def model_name(model):
    """The model name without the provider prefix (everything before the first slash)."""
    return model.split("/", 1)[1] if "/" in model else model


def whitespace_in(name):
    """The first whitespace or Unicode format character in a model name, if any."""
    return next(
        (character for character in name if character.isspace() or unicodedata.category(character) == "Cf"),
        None,
    )


def vendor_of(model):
    """The vendor guessed from the start of the model name; unknown when no prefix fits."""
    name = model_name(model).casefold()
    for prefix, vendor in VENDORS:
        if name.startswith(prefix):
            return vendor
    return "unknown"


def blocks_in(text, source):
    """Yield one dict per block in text: where it starts, its keys, repeated keys."""
    source = source.translate(DISPLAY_ESCAPES)
    block = None
    for number, line in enumerate(LINE_BREAK.split(text), start=1):
        match = KEY_LINE.fullmatch(line)
        key = match.group(1) if match else None
        if key == START_KEY:
            if block is not None:
                yield block
            block = {
                "source": source,
                "line": number,
                "keys": {START_KEY: match.group(2)},
                "repeated": [],
            }
        elif block is None:
            continue
        elif key in KEYS:
            if key in block["keys"]:
                block["repeated"].append(key)
            else:
                block["keys"][key] = match.group(2)
        else:
            yield block
            block = None
    if block is not None:
        yield block


def parse_findings(value):
    """Parse exactly one bounded decimal count per severity."""
    parts = re.split(r"[ \t]+", value, maxsplit=len(FINDING_KEYS))
    if len(parts) != len(FINDING_KEYS):
        return None
    findings = {}
    for part in parts:
        match = FINDING.fullmatch(part)
        if match is None:
            return None
        severity, count = match.groups()
        findings[severity] = int(count)
    return findings if len(findings) == len(FINDING_KEYS) else None


def evaluate(block, head, link_error):
    """Decide one block: its decision, the reason, and the values the block carries."""
    keys = block["keys"]
    seen = {
        "reviewer_tool": keys.get("Reviewer-Tool", ""),
        "reviewer_model": keys.get("Reviewer-Model", ""),
        "author_model": keys.get("Author-Model", ""),
        "reviewed_head": keys.get("Reviewed-Head", ""),
        "read_only": keys.get("Read-Only", ""),
    }
    if link_error:
        return "rejected", link_error, seen
    version = keys.get(START_KEY, "")
    if version.strip() and version != VERSION:
        reason = "Review-Evidence %s is not %s" % (show(version), VERSION)
        return "rejected", reason, seen
    if block["repeated"]:
        return "rejected", "repeated keys: %s" % ", ".join(block["repeated"]), seen
    missing = [key for key in MANDATORY_KEYS if key not in keys]
    if missing:
        return "rejected", "missing keys: %s" % ", ".join(missing), seen
    empty = [key for key in MANDATORY_KEYS if not keys[key].strip()]
    if empty:
        reason = "empty keys: %s" % ", ".join(empty)
        if "Findings" in empty:
            reason += ", observed Findings: %r" % keys["Findings"]
        return "rejected", reason, seen
    head_seen = keys["Reviewed-Head"]
    if not HEAD_SHA.fullmatch(head_seen):
        reason = "Reviewed-Head %s is not 40 lowercase hex characters (PR head %s)"
        return "rejected", reason % (show(head_seen), head), seen
    if head_seen != head:
        return "rejected", "Reviewed-Head %s != PR head %s" % (head_seen, head), seen
    tool = keys["Reviewer-Tool"]
    if tool not in READ_ONLY_FOR_TOOL:
        reason = "Reviewer-Tool %s is not one of %s"
        tools = ", ".join(sorted(READ_ONLY_FOR_TOOL))
        return "rejected", reason % (show(tool), tools), seen
    if keys["Read-Only"] != READ_ONLY_FOR_TOOL[tool]:
        reason = "Read-Only %s is not %s, the value for %s"
        expected = READ_ONLY_FOR_TOOL[tool]
        return "rejected", reason % (show(keys["Read-Only"]), expected, tool), seen
    findings = parse_findings(keys["Findings"])
    if findings is None:
        reason = "Findings %s must give one decimal count per severity (0 to 999999999, no leading zeros)"
        return "rejected", reason % show(keys["Findings"]), seen
    decision, reason, seen = judge(keys, seen)
    if decision == "counted":
        seen["findings"] = findings
    return decision, reason, seen


def judge(keys, seen):
    """The vendor and model rule for a block whose form is complete and head matches."""
    author, reviewer = keys["Author-Model"], keys["Reviewer-Model"]
    for key, model in (("Reviewer-Model", reviewer), ("Author-Model", author)):
        name = model_name(model)
        space = whitespace_in(name)
        if space is not None:
            if space.isspace():
                reason = "%s %s has whitespace in the model name (U+%04X)"
                return "rejected", reason % (key, show(model), ord(space)), seen
            reason = "%s %r has a Unicode format character in the model name (U+%04X)"
            return "rejected", reason % (key, model, ord(space)), seen
    reviewer_seen, author_seen = show(reviewer), show(author)
    reviewer_vendor = vendor_of(reviewer)
    if author.casefold() == "human":
        reason = "Author-Model is human, so reviewer %s (%s) counts whatever its vendor"
        return "counted", reason % (reviewer_seen, reviewer_vendor), seen
    if author.casefold() == "unknown":
        return "rejected", "Author-Model is unknown", seen
    if reviewer_vendor == "unknown":
        reason = "Reviewer-Model %s has an unknown vendor" % reviewer_seen
        return "rejected", reason, seen
    author_vendor = vendor_of(author)
    if author_vendor == "unknown":
        reason = "Author-Model %s has an unknown vendor" % author_seen
        return "rejected", reason, seen
    if author_vendor != reviewer_vendor:
        reason = "vendors differ: reviewer %s, %s" % (reviewer_seen, reviewer_vendor)
        reason += ", author %s, %s" % (author_seen, author_vendor)
        return "counted", reason, seen
    if model_name(reviewer).casefold() == model_name(author).casefold():
        reason = "reviewer %s is the author's model %s (%s, provider prefixes removed)"
        reason += "; a model is not its own reviewer"
        return "rejected", reason % (reviewer_seen, author_seen, reviewer_vendor), seen
    models = "%s vs %s" % (reviewer_seen, author_seen)
    if not keys.get("Same-Vendor-Reason", "").strip():
        reason = "same vendor %s, models differ (%s), but Same-Vendor-Reason is empty"
        return "rejected", reason % (reviewer_vendor, models), seen
    reason = "same vendor %s, models differ (%s), Same-Vendor-Reason is given"
    if keys["Reviewer-Tool"] == "claude-code":
        reason += ", but claude-code is a Claude Code subagent"
        return "rejected", reason % (reviewer_vendor, models), seen
    return "counted", reason % (reviewer_vendor, models), seen


def check_file(status, path, option, limit):
    """Refuse non-regular files and files exceeding this option's limit."""
    if not stat.S_ISREG(status.st_mode):
        raise InputError("%s %s is not a regular file" % (option, path), refused_path=path)
    if status.st_size > limit:
        reason = "%s %s is larger than %d MiB (%d bytes)" % (
            option, path, limit >> 20, status.st_size
        )
        raise InputError(reason, refused_path=path)


def read_file(path, option, limit):
    """Read an input file after checking its type and size."""
    try:
        check_file(os.stat(path), path, option, limit)
        # Keep a FIFO swapped in after stat from blocking open, then verify the open file.
        with open(
            path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)
        ) as handle:
            check_file(os.fstat(handle.fileno()), path, option, limit)
            data = handle.read(limit + 1)
    except OSError as error:
        raise InputError(
            "cannot read %s %s: %s" % (option, path, error.strerror or error)
        ) from error
    if len(data) > limit:
        reason = "%s %s grew beyond %d MiB while reading" % (option, path, limit >> 20)
        raise InputError(reason, refused_path=path)
    return data


def body_sources(path):
    """Read the array of comment bodies and give each body its own source label."""
    data = read_file(path, "--bodies-json", BODIES_LIMIT)
    try:
        bodies = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise InputError("--bodies-json %s is not JSON: %s" % (path, error)) from error
    if not isinstance(bodies, list):
        raise InputError("--bodies-json %s is not a JSON array" % path)
    if all(isinstance(body, str) for body in bodies):
        return [("%s[%d]" % (path, index), body) for index, body in enumerate(bodies)]

    sources = []
    for index, body in enumerate(bodies):
        if isinstance(body, str):
            sources.append(("%s[%d]" % (path, index), body))
        elif isinstance(body, dict) and all(isinstance(body.get(key), str) for key in ("source", "body")):
            sources.append((body["source"], body["body"]))
        else:
            reason = "--bodies-json %s: element %d is not a string or an object with string source and body"
            raise InputError(reason % (path, index))
    return sources


def evidence_ids(posts):
    """Collect full-line evidence IDs from PR comment bodies."""
    ids = set()
    for _, body in posts:
        for line in LINE_BREAK.split(body):
            match = EVIDENCE_ID_LINE.fullmatch(line)
            if match:
                ids.add(match.group(1))
    return ids


def stdin_text():
    """The text on stdin; a closed stdin is empty."""
    if sys.stdin is None:
        return ""
    return sys.stdin.buffer.read().decode("utf-8", "replace")


def fail(message, as_json, *, refused_path=None):
    """Print the input error in the chosen format and return exit code 2."""
    message = message.translate(DISPLAY_ESCAPES)
    if as_json:
        report = {"error": message, "counted": None, "rejected": None, "blocks": []}
        print(json.dumps(report, sort_keys=True))
    if refused_path is not None:
        path = refused_path.translate(DISPLAY_ESCAPES)
        print("review-evidence: refused %s: %s" % (path, message), file=sys.stderr)
    elif not as_json:
        print("review-evidence error: %s" % message, file=sys.stderr)
    return 2


def block_record(block, decision, reason, seen):
    """One block as a JSON object: where it was, the decision, the reason, its values."""
    record = {
        "source": block["source"],
        "line": block["line"],
        "decision": decision,
        "reason": reason,
    }
    record.update(seen)
    return record


def format_findings(findings):
    """Render the counts in severity order."""
    return " ".join("%s=%d" % (severity, findings[severity]) for severity in FINDING_KEYS)


def report(results, as_json, file_errors):
    """The per-block results, totals and any evidence file errors in the chosen format."""
    counted = 0
    findings_total = dict.fromkeys(FINDING_KEYS, 0)
    for _, decision, _, seen in results:
        if decision == "counted":
            counted += 1
            for severity, count in seen["findings"].items():
                findings_total[severity] += count
    rejected = len(results) - counted
    if as_json:
        blocks = [block_record(*result) for result in results]
        document = {
            "counted": counted, "rejected": rejected, "blocks": blocks,
            "findings_total": findings_total,
        }
        if file_errors:
            document.update(error="; ".join(file_errors), incomplete=True)
        return json.dumps(document, indent=2, sort_keys=True)
    lines = []
    for block, decision, reason, seen in results:
        if decision == "counted":
            reason += " (findings: %s)" % format_findings(seen["findings"])
        location = block["source"]
        if block["line"] is not None:
            location += ":%d" % block["line"]
        lines.append("%s: %s [%s]" % (decision, reason, location))
    lines.append("review-evidence findings_total %s" % format_findings(findings_total))
    lines.append("review-evidence counted=%d rejected=%d" % (counted, rejected))
    return "\n".join(lines)


def parse_args(argv):
    """Parse the head, comment sources and report format."""
    parser = ArgumentParser(
        prog="review_evidence.py",
        description="Count Review-Evidence v1 blocks by vendor and model rules.",
    )
    parser.add_argument(
        "--head",
        required=True,
        metavar="SHA",
        help="head commit: 40 lowercase hex characters",
    )
    parser.add_argument(
        "--evidence",
        action="append",
        default=[],
        metavar="FILE",
        help="a text file containing one comment, linked by SHA-256 in a PR post; repeatable",
    )
    parser.add_argument(
        "--bodies-json",
        metavar="FILE",
        help="a JSON array of comment strings or objects with source and body fields",
    )
    parser.add_argument(
        "--json", action="store_true", help="print one JSON object instead of lines"
    )
    return parser.parse_args(argv)


def main(argv):
    """Read the text, decide every block and print the report; return the exit code."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    args = parse_args(argv)
    if not HEAD_SHA.fullmatch(args.head):
        reason = "--head must be 40 lowercase hex characters, got %s" % show(args.head)
        return fail(reason, args.json)
    sources = [("stdin", stdin_text(), None)]
    posts = body_sources(args.bodies_json) if args.bodies_json is not None else []
    pr_ids = evidence_ids(posts) if args.evidence else set()
    results = []
    file_errors = []
    for path in args.evidence:
        try:
            data = read_file(path, "--evidence", EVIDENCE_LIMIT)
        except InputError as error:
            reason = str(error).translate(DISPLAY_ESCAPES)
            block = {"source": path.translate(DISPLAY_ESCAPES), "line": None}
            file_errors.append(reason)
            results.append((block, "rejected", reason, {}))
            continue
        digest = hashlib.sha256(data).hexdigest()
        link_error = None
        if args.bodies_json is None:
            link_error = "file sha256 %s cannot be linked: no PR posts (--bodies-json absent)" % digest
        elif digest not in pr_ids:
            link_error = "file sha256 %s has no matching Review-Evidence-Id in PR posts" % digest
        sources.append((path, data.decode("utf-8", "replace"), link_error))
    sources.extend((source, body, None) for source, body in posts)
    counted_readings = set()
    for source, text, link_error in sources:
        for block in blocks_in(text, source):
            decision, reason, seen = evaluate(block, args.head, link_error)
            if decision == "counted":
                keys = block["keys"]
                reading = (
                    keys["Reviewer-Model"], keys["Reviewed-Head"], keys["Reviewed-At"],
                    tuple(seen["findings"][severity] for severity in FINDING_KEYS),
                )
                if reading in counted_readings:
                    decision, reason = "rejected", "duplicate review evidence"
                    del seen["findings"]
                else:
                    counted_readings.add(reading)
            results.append((block, decision, reason, seen))
    print(report(results, args.json, file_errors))
    if file_errors:
        return 2
    return 0 if counted_readings else 3


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except InputError as error:
        sys.exit(fail(str(error), "--json" in sys.argv[1:], refused_path=error.refused_path))
