# ADR-007: Second-Opinion Reviewer — Fresh GLM-5.4 Read-Only Session

## Status
Superseded by ADR-008

## Date
2026-11-30

## Context

ADR-004 route A names `code-reviewer + Codex CLI review` as the second
opinion read for source-code changes (`rules/delegation.md`, the
`codex-review` skill, `codex-parallel.sh --review`). That makes the review
route depend on a ChatGPT / OpenAI account: no Codex subscription, no
second opinion.

Decision of 2026-11-30: the second-opinion reviewer moves from Codex
CLI to GLM-5.4, so that the review route no longer depends on a ChatGPT /
OpenAI account.

### What a same-model second read can and cannot prove

A second read by the same model family in a **fresh context** sees the diff
and the evidence, not the implementer's reasoning trail. It can catch what
the implementer rationalized on the way to the change.

It is **not an independent vendor**. A fresh context does not give the
second reader a different set of blind spots from the first, so correlated
misses remain possible. The second read is therefore not an objectivity
proof. The objectivity proof stays with falsifiable tests (a test that
fails when the bug exists) and measured probes (a command and its raw
output).

### Constraint of the `review` agent

The `review` agent of the OpenCode guardrails profile is read-only by
construction: its permission block denies everything by default and allows
file reads (`read`, `grep`, `glob`, `list`) plus a short list of read-only
commands (`git diff`, `git status`, `git show`, `git log`, `gh pr checks`,
`gh pr view`, `gh pr diff`). Tests, builds and arbitrary commands are not
available to it. A reviewer that cannot execute cannot verify a claim by
re-running it.

## Decision

### Route A reviewer = a fresh GLM-5.4 read-only session

```bash
opencode2 run --agent review --model zai-coding-plan/glm-5.4 "$(cat <prompt-file>)"
```

Measured 2026-11-30. Each review starts a fresh session; nothing is carried
over from the implementer's context.

- **The prompt carries the evidence.** It must contain the diff range and
  the implementer's probe outputs (the commands that were run and their raw
  output), next to the review question.
- **Unchecked claims come back as questions.** A claim the reviewer cannot
  check from the evidence in the prompt is returned as a question for the
  implementer to measure, not reported as a finding.
- **Recording is unchanged.** The review is recorded as a PR comment, as
  before.

### Routes B and C are unchanged

The remaining Codex dependencies are named explicitly:

- **Route B** — handover document created by Claude Code and passed to Codex
  by the user (`skills/handover`, ADR-004).
- **Route C** — Codex as implementer through `codex-parallel.sh` /
  `codex-orchestrate.sh` (ADR-004).

The `codex-review` skill and `codex-parallel.sh --review` stay in the
repository. They are no longer the designated second-opinion route; they
serve an explicit request for a Codex review.

### No hook, no script

This decision changes documentation and rules only. Review discipline
remains guidance in `rules/*.md`, as ADR-006 established; nothing here adds
a hook, a script, or a required check.

## Alternatives

| Option | Rejection Reason |
|--------|-----------------|
| Keep Codex CLI as the second-opinion reviewer | Keeps the review route dependent on a ChatGPT / OpenAI account, the dependency removed by the decision of 2026-11-30 |
| Claude Code on the z.ai provider with `claude -p` | Removes the OpenAI dependency, but the reviewer then runs in the implementer's own harness (same settings, hooks and skills), so its isolation is a fresh context only and read-only depends on how it is invoked rather than on an agent-level permission boundary. Not measured for this decision |

## Consequences

**Pros:**
- The review route no longer needs a ChatGPT / OpenAI account; it runs on
  the z.ai Coding Plan subscription.
- The reviewer cannot modify the worktree: read-only is enforced by the
  agent's permission block, not by prompt discipline.
- A fresh session per review means no carry-over of the implementer's
  assumptions.

**Cons / explicit limits:**
- The second read is a fresh context, not an independent vendor. Correlated
  blind spots remain; objectivity still has to be proven by falsifiable
  tests and measured probes, never by the existence of a second opinion.
- The reviewer cannot execute. Its findings are bounded by the evidence in
  the prompt: an implementer who omits probe outputs should expect
  questions instead of findings.
- Guidance only, not hook-enforced (consistent with ADR-006). Compliance is
  the agent's and the human reviewer's.
- `rules/delegation.md` and `skills/codex-review/SKILL.md` take effect in
  Claude Code only after `setup.sh` copies them to `~/.claude/` — a
  separate deployment step from merging this ADR.
