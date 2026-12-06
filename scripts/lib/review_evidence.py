#!/usr/bin/env python3
"""Count Review-Evidence v1 blocks that are a review by another vendor or model.

    python3 -I review_evidence.py --head <40 lowercase hex> [--evidence FILE]...
        [--bodies-json FILE] [--json] [< text]

Stdin and each --evidence FILE are each one comment. Each JSON array entry from
--bodies-json FILE is another comment, either a string or an object with string
source and body fields. Blocks never span comments. Both options accept only
regular files, up to 1 MiB for --evidence and 16 MiB for --bodies-json. Nothing is fetched.
A block starts at a line whose key is ``Review-Evidence`` and is that line plus the
consecutive lines whose key is one of ``KEYS``. A blank line, a line with any other
key, or the end of the text ends it. Every block prints one line, ``counted:`` or
``rejected:`` with the reason and where the block was found, then one summary line
``review-evidence counted=<n> rejected=<m>``.

A block counts when all of these hold:
  - all eight mandatory keys are present and not empty
    (Same-Vendor-Reason is optional)
  - Reviewed-Head is 40 lowercase hex characters and equals --head exactly
  - Reviewer-Tool is codex, opencode or claude-code and Read-Only is the value
    of that tool
  - Model names contain no whitespace or Unicode format characters (Cf) after
    removing the provider prefix.
    Vendor detection and model comparison use casefold on the resulting names.
  - Author-Model human counts with any reviewer vendor, including unknown.
    For a model author, both vendors must be known. Different vendors count.
    同じ vendor の別 model への fallback は、Claude Code の subagent 以外の起こし方で。
    A same-vendor fallback requires different models and a non-empty
    Same-Vendor-Reason, and uses a Reviewer-Tool other than claude-code.

Reviewed-At and Findings are checked for presence only, not for format.

Exit codes: 0 at least one block counted, 2 bad input, 3 no block counted.
"""

import argparse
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
SHOW_LIMIT = 60
EVIDENCE_LIMIT = 1 << 20
BODIES_LIMIT = 16 << 20


class InputError(Exception):
    """The caller's input is wrong: exit 2."""

    def __init__(self, message, *, refused_path=None):
        super().__init__(message)
        self.refused_path = refused_path


def show(value):
    """Display a short value on a single line in a reason."""
    value = str(value)
    if len(value) > SHOW_LIMIT:
        value = value[:SHOW_LIMIT] + "..."
    return value if "".join(value.splitlines()) == value else repr(value)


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


def evaluate(block, head):
    """Decide one block: its decision, the reason, and the values the block carries."""
    keys = block["keys"]
    seen = {
        "reviewer_tool": keys.get("Reviewer-Tool", ""),
        "reviewer_model": keys.get("Reviewer-Model", ""),
        "author_model": keys.get("Author-Model", ""),
        "reviewed_head": keys.get("Reviewed-Head", ""),
        "read_only": keys.get("Read-Only", ""),
    }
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
        return "rejected", "empty keys: %s" % ", ".join(empty), seen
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
    return judge(keys, seen)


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


def stdin_text():
    """The text on stdin; a closed stdin is empty."""
    if sys.stdin is None:
        return ""
    return sys.stdin.buffer.read().decode("utf-8", "replace")


def fail(message, as_json, *, refused_path=None):
    """Print the input error in the chosen format and return exit code 2."""
    if as_json:
        report = {"error": message, "counted": None, "rejected": None, "blocks": []}
        print(json.dumps(report, sort_keys=True))
    if refused_path is not None:
        print("review-evidence: refused %s: %s" % (refused_path, message), file=sys.stderr)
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


def report(results, as_json):
    """The per-block lines or objects, and the totals, in the chosen format."""
    counted = sum(1 for result in results if result[1] == "counted")
    rejected = len(results) - counted
    if as_json:
        blocks = [block_record(*result) for result in results]
        document = {"counted": counted, "rejected": rejected, "blocks": blocks}
        return json.dumps(document, indent=2, sort_keys=True)
    lines = [
        "%s: %s [%s:%d]" % (decision, reason, block["source"], block["line"])
        for block, decision, reason, seen in results
    ]
    lines.append("review-evidence counted=%d rejected=%d" % (counted, rejected))
    return "\n".join(lines)


def parse_args(argv):
    """Parse the head, comment sources and report format."""
    parser = argparse.ArgumentParser(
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
        help="a text file containing one comment; repeatable",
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
    sources = [("stdin", stdin_text())]
    sources += [
        (path, read_file(path, "--evidence", EVIDENCE_LIMIT).decode("utf-8", "replace"))
        for path in args.evidence
    ]
    if args.bodies_json is not None:
        sources += body_sources(args.bodies_json)
    results = []
    for source, text in sources:
        for block in blocks_in(text, source):
            results.append((block,) + evaluate(block, args.head))
    print(report(results, args.json))
    return 0 if any(result[1] == "counted" for result in results) else 3


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except InputError as error:
        sys.exit(fail(str(error), "--json" in sys.argv[1:], refused_path=error.refused_path))
