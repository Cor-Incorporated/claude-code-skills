# ADR-004: Codex Large-Scale Delegation Model

## Status
Accepted

Amended 2026-12-06: route A follows the [second-reader conditions in ADR-008](008-second-reader-by-condition.md) (writer concurrency amended by ADR-008).

## Date
2026-03-23

## Context

### Platform Architecture Difference

- **Codex** ("box model"): Works in isolated sandbox. Returns diffs. Internal sub-agents (max_threads=6) can autonomously split tasks.
- **Claude Code** ("workshop model"): Works in local environment. PostToolUse/PreToolUse hooks enforce quality deterministically.

### Codex Quality Loop Gap

Codex has no PostToolUse/PreToolUse hooks (as of March 2026).
ADR-001's Quality Loop does not run inside Codex.

## Decision

### 3-Phase Model

```
Claude Code (plan & design)
  ├─ Requirements summary (no split instructions)
  └─ Send as ONE large request to Codex
        ↓
Codex (large-scale implementation)
  ├─ Autonomously splits tasks
  ├─ Internal sub-agent parallel execution
  └─ Integrates and returns diff
        ↓
Claude Code (quality gate) ← MANDATORY
  ├─ PostToolUse Quality Loop (lint the diff)
  ├─ code-reviewer + second reader (ADR-008)
  ├─ Run change-related tests
  └─ Quality OK → create PR
```

### Redefinition of "1 Task Limit"

- **Old**: Only small single tasks. Large work uses Agent Team.
- **New**: Send as "one request" regardless of size. Internal splitting is Codex's autonomous decision. [ADR-008 limits writers](008-second-reader-by-condition.md#writer-concurrency-and-enforcement) to one at a time per repository worktree and excludes read-only readers from that limit.

### Codex Prompt Design

Include: goal, constraints, test requirements, coding standards, scope, prohibitions
Exclude: specific split instructions (let Codex decide)

### Agent Team vs Codex

| Condition | Owner | Reason |
|-----------|-------|--------|
| Real-time interaction needed | Claude Code | Codex is async |
| Interdependent implementation | Agent Team | Needs immediate cross-reference |
| Large-scale, autonomous | **Codex (1 request)** | Internal splitting efficient |
| 2+ independent but small | Agent Team | Not worth Codex startup |
| Quality-critical path | Claude Code + Agent Team | Quality Loop runs real-time |

### Quantitative Selection Criteria (#208)

| 特性 | サブエージェント (Agent) | Codex CLI 経路C | Agent Team (TeamCreate) |
|------|------------------------|----------------|------------------------|
| 変更ファイル数 | 1-2 | 3+ | 2+独立 |
| 必要コンテキスト | <500行 | 1000+行 | 各タスク独立 |
| 反復サイクル | 1-shot | impl→test→lint loop | 並行1-shot |
| 実行時間目安 | <5分 | 5分+ | 各<5分 |
| 例 | バグ修正, テスト追加, 調査 | リファクタ, 統合変更, 大規模実装 | 独立feature並行開発 |

Enforced by: `hooks/enforce-codex-delegation.sh` (PreToolUse, Agent matcher, advisory warning)

## Alternatives

| Option | Rejection Reason |
|--------|-----------------|
| CC splits then sends multiple to Codex | Wastes CC context window |
| Agent Team only, no Codex | CC context exhaustion on large tasks |
| No Quality Loop post-processing | Codex has no hooks; quality unverified |

## Consequences

- CC context consumption: **greatly reduced** (prompt only)
- Codex capability utilization: **internal sub-agents maximized**
- Quality assurance: **compensated by post-receive Quality Loop**
