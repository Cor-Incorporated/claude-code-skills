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

- `skills/` の 16 skill を削除した（中身は git の履歴にある）。残るのは 10。配備済みの写しは `rm -rf` ではなく、下の manifest の `repo-retired` 群として archive へ移す（写しに手元の変更があっても残る）。
- `config/skill-slim.json` に退役 skill を群ごとに列挙し、群ごとに対象の置き場を決めた（gstack・管理元なし・uipro・repo-retired は `~/.claude/skills`、Cloudflare は Claude・Codex・OpenCode・`~/.agents` の 4 つ、Cursor の GCP は `~/.cursor/skills` だけ）。`scripts/slim-skills.py` はその置き場から `~/.claude/skills-archive/<日付>/<置き場>/<名前>` へ**移す**（削除しない）。既定は dry-run、`setup.sh` は `--apply` で呼ぶ。
  - 何も動かさずに exit 2: repo-owned の skill（大文字小文字を問わない）・1 つの directory 名でない名前・重複（大文字小文字を問わない）・対象の無い群。
  - 置き場そのもの、または HOME から下の途中の directory が symlink なら、その置き場は飛ばす（共有先を空にしない）。
  - 移動の失敗は名前を出して残りを続け、件数を出して exit 1。
- `setup.sh` は uipro-cli を入れない。gstack は入れ続け、入れた後に manifest で間引く（`/gstack-upgrade` の後も次の `setup.sh` で同じ形に戻る）。
- `settings.json` の `enabledPlugins` で code-review・frontend-design・gopls-lsp を false にした。`scripts/check-plugin-ids.py` は settings.json で明示的に false の plugin を「意図した停止」と読み、改名の疑いとして setup を止めない（false を書かずに外した場合は従来どおり止める）。

戻し方: skill は archive から元の置き場へ `mv` で戻す（repo の skill も同じ。中身は git の履歴にもある）。plugin は `enabledPlugins` を true に戻す。

実 HOME での dry-run（2026-12-15）: `142 skills to archive from 5 directories, 0 failed (dry-run)`。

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

結果は 6.2 に記録した。

## 6. 結果

### 6.1 OpenCode の実環境（2026-12-15）

Cor-Incorporated/opencode の upstream 同期 branch（`chore/upstream-sync-20261215`）から build した CLI `2.5.1-cor.1` を、その branch の guardrails launcher で起動した。HOME・XDG は scratch。`~/.claude/skills`・`~/.agents/skills`・`~/.config/opencode/skills` は実物を写し、この PR の `RETIRED_SKILLS` の prune と `slim-skills.py --apply` をその写しに適用した（104 件を archive へ移動）。

`run -m cor-local/qwen3.8-flash-next` で model 自身に skill tool の一覧を答えさせた結果: 残す 24 skill・profile の 7 skill・組み込みの 2 つ（`opencode`・`report`）だけが見え、退役した skill は 1 つも出なかった。

### 6.2 `claude plugin eval`（2026-12-15、model sonnet・judge haiku・各 case 2 run）

| case | full（退役前 26 skill） | slim（残す 10 skill） | plugin なし（基準） |
|---|---|---|---|
| 残す skill が発火（10 case・20 run） | 16/20（security-review 0/2・ui-skills 0/2） | **20/20** | 1/20（組み込みの security-review） |
| 退役 skill の領域で退役 skill が発火 | brainstorming 2/2・plan 2/2・bugfix 0/2・tdd-workflow 0/2 | 0/8（存在しない） | 0/8 |
| その領域の答えが役に立つ（llm 判定） | 8/8 | **8/8** | 8/8 |
| skill を使わない質問で skill が発火 | 0/4 | 0/4 | 0/4 |

費用: slim（基準を含む）$2.95・154 秒、full $2.13・94 秒。

読み方:

- 残す skill は slim で全部発火した。full では security-review と ui-skills が 1 度も発火しなかった。退役させた似た skill（code-reviewer・ui-design-system など）と競っていた分がなくなった。
- brainstorming と plan は、その言い回しの依頼なら full で発火する。ただし 90 日の実ログでは 4 エージェントとも 0 回で、slim でも基準でも答えは 8/8 役に立つと判定された。退役で失うものは見つからなかった。
- skill を要らない質問に skill が割り込むことは、どの arm にも無かった。
