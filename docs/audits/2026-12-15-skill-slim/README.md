# 2026-12-15 skill / plugin のスリム化（4 エージェントの実使用から）

対象: Claude Code・Codex・Cursor・OpenCode が読む開発用の skill と Claude Code の plugin。
窓: 2026-09-16 〜 2026-12-15（90 日）。集計は個人名・顧客名を含まない件数だけをここに残す。

## 1. 数え方

| エージェント | 「使った」と数えたもの | ログ |
|---|---|---|
| Claude Code | `Skill` tool の呼び出し（`input.skill`）、`Agent` の `subagent_type`、`mcp__plugin_*` の呼び出し | `~/.claude/projects/**/*.jsonl` |
| Codex | model 自身の tool 呼び出し（`function_call` / `custom_tool_call`）の引数にある `skills/<name>/SKILL.md` | `~/.codex/sessions/**` |
| Cursor | assistant の `tool_use` の入力にある `skills/<name>/SKILL.md` | `~/.cursor/projects/*/agent-transcripts/**` |
| OpenCode | `skill` tool の呼び出し（1.x `part`・2.x `session_message`）と assistant の `agent` | `~/.local/share/opencode/*.db`・`~/.opencode-2/data/opencode/opencode.db` |

developer message・world_state・tool の出力に出る skill の一覧は数えない（Codex は全セッションの冒頭に全 skill の path を並べるので、それを数えると 1 skill あたり 100 件を超える偽の使用になる）。

worktree は `~/Developer/*/.worktrees/<agent>/*`・`~/.codex/worktrees`・`~/.cursor/worktrees` のうち 90 日以内に更新されたものを数え、その repository の構成（`package.json`・`go.mod`・`pyproject.toml`・`wrangler.*`・`Package.swift` など）を見た。

## 2. 実使用（90 日、件数）

| skill | Claude | Codex | Cursor | OpenCode | 判定 |
|---|---:|---:|---:|---:|---|
| handover | 9 | 15 | 2 | 1 | 残す |
| repo-clean | 18 | 0 | 0 | 1 | 残す |
| slack-draft | 6 | 0 | 0 | 0 | 残す |
| gws-workspace | 2 | 0 | 0 | 0 | 残す |
| review-loop | 0 | 6 | 1 | 0 | 残す |
| ui-skills | 0 | 31 | 0 | 1 | 残す |
| codex-review | 0 | 0 | 0 | 1 | 残す |
| test-falsify | 0 | 0 | 0 | 2 | 残す（rules/testing.md が参照） |
| security-review | 0 | 0 | 0 | 1 | 残す |
| file-organizer | 0 | 0 | 0 | 1 | 残す |
| repo の他 16 skill | 0 | 0 | 0 | 0 | 退役 |
| wrangler / workers-best-practices / durable-objects / cloudflare | 2 / 0 / 0 / 0 | 64 / 36 / 4 / 1 | 0 | 0 | 残す |
| Cloudflare の他 15 skill | 0 | 0 | 0 | 0 | 退役 |
| gstack: make-pdf / office-hours / ship / browse | 2 / 0 / 0 / 0 | 0 | 0 | 0 / 1 / 1 / 1 | 残す（gstack 本体・`_gstack-command`・`gstack-upgrade` も） |
| gstack の他 51 skill | 0 | 0 | 0 | 0 | 退役 |
| tdd / e2e / git-conventions（管理元なし） | 0 | 0 | 0 | 5 / 2 / 1 | 残す |
| blog・build-fix・dev-guidelines・docs-sync・pr-review・refactor-clean・wave-report（管理元なし） | 0 | 0 | 0 | 0 | 退役 |
| ui-ux-pro-max（uipro-cli） | 0 | 0 | 0 | 0 | 退役・setup.sh が入れなくなる |
| Cursor の Google Cloud 7 skill | — | — | 0 | — | 退役 |

OpenCode の 2026-09-30〜10-01 の使用は、実在の project（JEPA）で subagent（backend-developer・python-pro・typescript-pro）が呼んだもので、試しの呼び出しではない。そのため tdd・e2e・git-conventions・office-hours・ship は残した。

Claude Code の plugin（`enabledPlugins`）:

| plugin | 90 日の使用 | 判定 |
|---|---|---|
| harness | `/harness-review` 32・`harness:reviewer` 32 | 残す |
| feature-dev | `feature-dev:code-reviewer` 10 | 残す |
| context7 | MCP 呼び出し 56 | 残す |
| code-review | 0（組み込みの `/code-review` と重複） | 無効化 |
| frontend-design | 0 | 無効化 |
| gopls-lsp | 0（90 日の worktree に Go の repository なし） | 無効化 |

90 日に更新された worktree の repository は Node/TS 12・Python 6・Docker 5・Supabase 2・Cloudflare 1・Next.js 1。Go・Swift・Terraform・GCP の構成はなかった。

## 3. 何を変えたか

- `skills/` の 16 skill を削除し `setup.sh` の `RETIRED_SKILLS` に加えた（`~/.claude/skills` から消える。中身は git の履歴にある）。残るのは 10。
- `config/skill-slim.json` に第三者・管理元なしの退役 skill を列挙し、`scripts/slim-skills.py` が 5 つの skill 置き場（`~/.claude/skills`・`~/.codex/skills`・`~/.config/opencode/skills`・`~/.agents/skills`・`~/.cursor/skills`）から `~/.claude/skills-archive/<日付>/<置き場>/<名前>` へ**移す**（削除しない）。既定は dry-run、`setup.sh` は `--apply` で呼ぶ。repo-owned の skill を列挙した manifest は何も動かさずに exit 2。
- `setup.sh` は uipro-cli を入れない。gstack は入れ続け、入れた後に manifest で間引く（`/gstack-upgrade` の後も次の `setup.sh` で同じ形に戻る）。
- `settings.json` の `enabledPlugins` で code-review・frontend-design・gopls-lsp を false にした。

戻し方: skill は archive から元の置き場へ `mv` で戻す。repo の skill は `git revert`。plugin は `enabledPlugins` を true に戻す。

## 4. 効果（skill 一覧の大きさ。name + description の文字数）

| 置き場 | 前 | 後 |
|---|---|---|
| `~/.claude/skills` | 114 skill・27,884 字 | 24 skill・7,756 字（毎ターン約 5,000 token 減） |
| `~/.codex/skills` | 32・7,550 字 | 17・4,534 字 |
| `~/.config/opencode/skills` | 19・3,838 字 | 4・822 字 |
| `~/.cursor/skills` | 7・6,542 字 | 0 |

## 5. evals

`evals/cases.json` の 16 case（残す skill の発火 10・退役した skill の領域 4・skill を使わない質問 2）。prompt はログで実際に skill を呼んだ依頼を、名前・顧客・repository を消して書き直したもの。`evals/build_arms.py` が `full`（退役前の 26 skill）と `slim`（残す 10 skill）の 2 つの local plugin を作り、`claude plugin eval` で同じ case を流す。

```bash
python3 -I docs/audits/2026-12-15-skill-slim/evals/build_arms.py /tmp/skill-slim-arms
claude plugin eval /tmp/skill-slim-arms/slim --trust-plugin --no-publish --model sonnet -j 4 --max-cost-usd 10 --threshold 0 --json slim.json
claude plugin eval /tmp/skill-slim-arms/full --trust-plugin --no-publish --model sonnet -j 4 --ablation none --max-cost-usd 10 --threshold 0 --json full.json
```

結果は 6 節に記録する。

## 6. 結果

### 6.1 OpenCode の実環境（2026-12-15）

Cor-Incorporated/opencode の upstream 同期 branch（`chore/upstream-sync-20261215`）から build した CLI `2.5.1-cor.1` を、その branch の guardrails launcher で起動した。HOME・XDG は scratch。`~/.claude/skills`・`~/.agents/skills`・`~/.config/opencode/skills` は実物を写し、この PR の `RETIRED_SKILLS` の prune と `slim-skills.py --apply` をその写しに適用した（104 件を archive へ移動）。

`run -m cor-local/qwen3.8-flash-next` で model 自身に skill tool の一覧を答えさせた結果: 残す 24 skill・profile の 7 skill・組み込みの 2 つ（`opencode`・`report`）だけが見え、退役した skill は 1 つも出なかった。

### 6.2 `claude plugin eval`

未実行。この Mac の `claude` CLI が未 login（`claude auth status` → `loggedIn: false`）で、eval の子プロセスが `Not logged in` で止まる（費用 0）。login の後に 5 節のコマンドで流し、ここに結果を追記する。
