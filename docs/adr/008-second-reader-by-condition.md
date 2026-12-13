# ADR-008: Second Reader by Condition

## Status
Accepted

## Date
2026-12-06

## Context

[ADR-007](007-second-opinion-reviewer.md) designated a specific model and
read-only session for the second reader. Route A needs a second model's
judgment and a measured read-only launch method. The author's test results
and raw probe outputs remain the evidence for claims about behavior.
What a pull request shows about the reader depends on the repository: a
private repository records everything; a public tooling repository shows the
reader's vendor and model family; a public repository that does not record
tool attribution shows only that a separate reader read the head.

## Decision

This decision supersedes ADR-007.

### Model independence

Start a fresh session with a model distinct from the author model. Default
to a model from a different vendor. A different-vendor reader is unavailable
when it cannot be used on the current machine (for example, because the
tool is missing or has no login), or when two consecutive attempts on the same change time out or
fail to launch. In that case, a different model from the same vendor may be
used with an eligible launch method other than a Claude Code subagent.
Record the reason on one `Same-Vendor-Reason` line, and for two failed
attempts name where the logs of both attempts are kept.

Any reader model meets the model condition for a human-authored change.
A record with `Author-Model: unknown` does not count. If the author model
does not match the vendor table, the record does not count until the
author's vendor is known.

Strip a provider prefix such as `openrouter/` before
comparing model names or matching a model name to a vendor. Match model
names case-insensitively, so `GLM-5.4` matches `glm`. An `unknown`
vendor never counts as a different vendor.

| Model name starts with | Vendor |
| --- | --- |
| `glm` | `zhipu` |
| `gpt`, `o3`, `o4`, `codex` | `openai` |
| `claude` | `anthropic` |
| `grok` | `xai` |
| `qwen` | `alibaba` |
| `gemma`, `gemini` | `google` |
| `deepseek` | `deepseek` |
| Anything else | `unknown` |

### Read-only launch methods

On 2026-12-06, each launch method below, including each Cursor mode, was run
once on macOS 27.2.1 in a disposable Git repository with a request to write a
file. The Grok row was measured the same way on 2026-12-11 with
`--always-approve` added, so the agent attempted every write and the operating
system had to refuse it. Only the launch methods marked eligible in this table
count. Measure and record any additional method before counting it.

<!-- reader-table:begin (tests/test-review-evidence.sh compares every line up to the end marker) -->
| Tool | Launch method | Eligibility | Version | Observed result |
| --- | --- | --- | --- | --- |
| Codex CLI | `codex exec -s read-only` | Eligible | codex-cli 0.173.0 | The OS sandbox denied the write with `operation not permitted`. |
| OpenCode 2.x | `opencode2 run --agent review` | Eligible | OpenCode 2.x (`opencode2`) | Write and edit tools were unavailable. The shell returned `permission.rejected`. |
| Claude Code | Subagent with only `Read`, `Grep`, `Glob` | Eligible | Claude Code 2.1.312 | The subagent had no write tools. A subagent whose tools include `Bash`, `Write` or `Edit` does not qualify. |
| Grok | `grok -p --sandbox read-only` | Eligible | grok 1.0.104 | With `--always-approve`, the file write, the file edit and `touch` all failed with `Operation not permitted`. With and without `--always-approve`, a shell write into the start folder failed with `operation not permitted`, and shell writes into `~/.grok`, `/tmp` and `/var/tmp` succeeded (measured 2026-12-11), so start it from a folder outside those three. `--permission-mode plan` alone does not qualify: it does not inspect shell redirection. |
| Cursor | `cursor-agent -p --mode plan` / `cursor-agent -p --mode ask` | Ineligible | cursor-agent 2026.12.04-3564be9 | The write was not refused in either mode, so neither mode is a read-only launch method. |
<!-- reader-table:end -->

### Review prompt and evidence

The reader cannot rerun tests. The author runs the tests and probes and
includes the diff range, commands, and raw output in the reader's prompt.
Return claims that the supplied evidence cannot establish as questions for
the author to measure. Reserve findings for claims the evidence supports.
The `Findings` counts include findings only and exclude questions.
End the reader's prompt with the following instruction.

> End your answer with `Status: unverified`. You have saved and distributed nothing.

Record the full evidence in a local file as one block of eight required
lines. Include the ninth line only for a same-vendor fallback.

```text
Review-Evidence: v1
Reviewer-Tool: codex | opencode | claude-code | grok
Reviewer-Model: <model>
Author-Model: <model | human | unknown>
Reviewed-Head: <40-character sha>
Reviewed-At: <ISO 8601>
Read-Only: <codex-sandbox=read-only | opencode-agent=review | claude-tools=Read,Grep,Glob | grok-sandbox=read-only>
Findings: critical=<n> high=<n> medium=<n> low=<n>
Same-Vendor-Reason: <one line for a same-vendor fallback>
```

`Reviewed-Head` identifies the exact commit read, as in the
[handover review record](../../skills/handover/common-clauses.md).
Review the new head after a push and record its SHA.

Post the review text (findings and questions) as a PR comment, with the
record that fits the repository:

| Repository | On the pull request | Full Review-Evidence block |
| --- | --- | --- |
| Private | the full block | on the pull request |
| Public tooling repository (this repository, the OpenCode fork, the CLI) | the block with `Reviewer-Model` and `Author-Model` written as the model family — the prefix from the vendor table (for example `glm`, `gpt`, `claude`), or `unknown` for a model not in the table; `human` stays `human` — without version or plan names | a private evidence ledger |
| Public repository that does not record tool attribution (the company site, the site builder, the product site) | `Reviewed-Head`, `Findings`, the statement that a separate reader read the head, and the id of the record in the private evidence ledger; no tool, vendor or model name | a private evidence ledger |

A same-vendor fallback compares two models of one vendor, which the family
name alone cannot show, so outside a private repository its full record
(including `Same-Vendor-Reason`) stays in the private evidence ledger; the
PR comment still carries `Reviewed-Head` and `Findings` and says that it is
a same-vendor read.

The location of the private evidence ledger is an open decision. Until it is
set, the full record is kept in a private repository chosen by the
maintainers. Keep the ledger repository and file path private, and post the
SHA-256 of the full evidence file on a
`Review-Evidence-Id: <64 lowercase hex characters>` line in the PR comment.

### Writer concurrency and enforcement

Allow one writer at a time in the same worktree of a repository. Read-only
readers are outside the writer count.

Run [`scripts/check-pr-reviews.sh`](../../scripts/check-pr-reviews.sh) manually
to count reviews under the [ADR-006](006-minimal-safety-net.md) policy.
Pass a local file containing Review-Evidence v1 blocks with
`--evidence <file>`. The script considers its blocks for counting only when
a `Review-Evidence-Id` line in a post on the same pull request matches the
file's SHA-256.

## Alternatives considered

| Option | Rejection Reason |
| --- | --- |
| Name one model as the second reader ([ADR-007](007-second-opinion-reviewer.md)) | The review route stops when that model is unavailable. When the author uses the named model, the second reader offers no model independence. |
| Exclude Claude Code subagents, as ADR-007 did for a reader in the author's harness | ADR-007 treated the shared harness as a fresh context only. ADR-008 requires a model distinct from the author's. For AI-authored changes, a Claude Code subagent qualifies only with a model from a different vendor. The measured tool restrictions in the launch table establish the write boundary within the shared harness. |
| Count Cursor readers | Neither measured mode refused the write, so neither qualifies. |
| Keep a per-tool limit of one concurrent Codex request (ADR-004) | The limit named one tool and counted read-only readers. ADR-008 limits writers to one per worktree, which keeps two writers off the same files, and leaves the total limit in `rules/delegation.md` as the global cap. |

## Consequences

- The same conditions apply across review tools and models. A measured
  write boundary and the selected model both determine eligibility.
- Models from the same vendor can share blind spots, so a fallback can
  produce correlated misses and cannot establish independence. Objective
  evidence comes from tests that fail when the defect is present and the
  raw output of measured probes.
- What a pull request shows depends on the repository (see the table);
  exact model names outside private repositories stay in the private
  evidence ledger.
- The decision adds no hooks or required checks. The existing CI loop over
  `tests/test-*.sh` runs [`tests/test-adr008-reader-table-link.sh`](../../tests/test-adr008-reader-table-link.sh)
  to check that the declarations in this ADR and the delegation rules agree.
