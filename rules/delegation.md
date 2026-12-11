# エージェント委任 → ADR-004

## 担当振り分け
- 対話・判断・設計 → Claude Code
- 2+独立タスク → Agent Team (TeamCreate)
- 1タスク+長時間+自律+大規模 → Codex CLI経路C (唯一のCodex条件)
- レビュー → code-reviewer + 第二読者（書いた model と別の model。既定は別 vendor。ADR-008）
- GitHub/Supabase操作 → Codex CLI
- 詳細は [ADR-004](../docs/adr/004-codex-delegation-model.md)（経路B/C）と [ADR-008](../docs/adr/008-second-reader-by-condition.md)（第二読者）。

## 並列上限
サブエージェント5-7 / Bash3-4 / 同じ作業木に書く腕 1 / Agent Team最大5 / 合計7以下（根拠 = 当日中に検収できる量。検収実績で較正）。「同じ作業木に書く腕 1」は作業木ごとの上限、「合計7以下」は全体の上限。検収不能時間帯の完了は「完了候補」として翌朝の検収キューへ。読み取り専用の第二読者は書く腕に数えない。

## 委任契約
委任は handover skill の契約 10 欄と H8 発射前補助 7 欄が必須。
one-shot 委任（検収往復なし）は禁止。

契約 10 欄の欄名は正本と一字一句一致させる:

1. 停止条件と最大反復
2. 報告間隔 / 無進捗タイムアウト
3. 課金上限
4. 発射前の実現可能性チェック
5. 人間ゲート列挙
6. 反証可能な完了条件
7. 事前スパイク回答欄
8. 完了条件の検査
9. 追加を提案しない
10. 強制点の実測表

H8 発射前補助 7 欄は契約 10 欄とは別枠で、各欄 20 文字以上:

### 一次資料
Issue・ADR・仕様のパスまたは URL と、どの要求を抽出したかを書く。

### 要求インベントリ
実装と照合する要求を全件列挙し、省略した要求は理由とともに記録する。

### 突合表
各要求と受入基準、実測証跡、未検証の限界を対応表で両側照合する。

### 標準質問
ユーザー像・審美・LLM 挙動境界・安全境界・セキュリティ境界を実装前に確認する。

### 北極星
目的到達を測るメトリクスと測定周期を書き、活動量だけを完了根拠にしない。

### 反証軸
F1 の軸・真理値、F2 の事故入力・再現入力、F3 の片側変異のいずれかを実装前に記載する。

### 撤収
成果の回収先と `active / recover / preserve / retire` のいずれかを書く。

これは宣言形式の強制であり、内容の真実性や実装前に書かれたことまでは機械判定できない。

## AI作成PR本文のH5マーカー書式

PRを作る前に変更パスを確認し、初版本文へ次の機械可読マーカーを証跡から記入する。最初のCI失敗を待って書式を学ばない。これは既存 `h5-admission` の入力契約を可視化する節であり、強制点そのものは変更しない。

実行環境を持たない変更は次の1行を使う。

```text
H5-E2E: none
```

実行環境を持つ変更はコマンドと20文字以上の生出力要約または安定ログパスを対にする。

```text
H5-E2E: <実際に実行したコマンド>
H5-E2E-OUT: <生出力要約または安定ログパス、20文字以上>
```

`hooks/**/*.sh`、`scripts/**/*.sh`、`settings.json`、`.github/workflows/**` の変更はguard/verifier PRとして、実測した内容を次の形で全て書く。

```text
H5-guard: yes
H5-NEGATIVE: <既知の事故入力と修正前red/exit結果>
H5-LEDGER: <発火がaidd_ledger_appendまたはguard-ledger.jsonlへ届く経路>
H5-RETIRE: <測定可能な撤収条件>
H5-SUBTRACTION: N/A
```

既存装置を廃止する場合だけ `H5-SUBTRACTION: N/A` の代わりに `H5-RETIRE-PR: <merge済みPR番号>` を使う。宣言と強制のpairを変更する場合は両側と片側変異を記録し、変更しない場合は該当なしを明示する。

```text
H5-PAIR: <宣言側> ↔ <強制側>; mutation=<片側変異のred結果>
H5-PAIR: N/A
```

「該当なし」を使えるのは `H5-E2E: none`（実行環境なし）、`H5-SUBTRACTION: N/A`（装置純増・廃止なし）、`H5-PAIR: N/A`（pair変更なし）だけである。構造パス変更の `H5-NEGATIVE` / `H5-LEDGER` / `H5-RETIRE` をN/Aで埋めてはならない。非構造PRでは不要なguardマーカーを省略する。`H5-PAIR` は可視化欄であり、現行h5の合否入力ではない。

## 診断プロトコル（可視化のみ）

これは可視化であり、hook・workflow・required check による強制ではない（C9 適用限界）。
修正前に、仮説を最安で壊す全体クエリを 1 本打つ。

- fleet 分布: 対象全体を状態・鮮度・tenant/org 別に集計し、逸脱数を先に出す。
- production callsite 数: production entrypoint 配下を `rg` し、実呼出し件数を先に数える。
- 実行 role: read-only query で `current_user` と `rolbypassrls` を確認する。

本番接続・資格情報・有料実行は人間ゲートを越えない。

## Git 履歴のツール帰属（可視化のみ）

AI が作成する非 merge commit の末尾に、次の trailer を 1 行記録する。

`Agent-Lane: <claude-code|codex|cursor|opencode>`

これは可視化であり強制ではない。Claude Code の Co-Authored-By は削除せず併記する。
trailer が無い、値が不正、または複数値が競合する commit は H10 で unknown として数える。

## Codex CLI 経路 B・C

- 経路B: ハンドオーバードキュメント → ユーザー経由（[skills/handover](../skills/handover/SKILL.md)）
- 経路C: `codex-parallel.sh` / `codex-orchestrate.sh`（実装）

経路B の起こし方は [skills/handover](../skills/handover/SKILL.md)、経路C の起こし方は [scripts/README.md](../scripts/README.md) を参照。

## 第二読者 → ADR-008

[ADR-008](../docs/adr/008-second-reader-by-condition.md) に従い、書いた model と別 vendor の model を新しい読み取り専用セッションで起動する。別 vendor の読み手がこの機械で使えない場合（例: 未導入・未ログイン）、または同じ変更で起動失敗か時間切れが 2 回続いた場合だけ、同じ vendor の別 model に切り替え、証跡に `Same-Vendor-Reason` を 1 行追加する（2 回の失敗が理由なら、2 回分の log の置き場を書く）。AI が書いた変更を Claude Code の subagent で読む場合は別 vendor の model を使う。

人が書いた変更はどの model でも読める。`Author-Model: unknown` の記録は数えない。author model が ADR-008 の vendor 表に無い場合は、vendor が分かるまで数えない。model 名は provider 接頭辞（`/` の前）を外し、大文字小文字を区別せずに照合する。

<!-- reader-table:begin (tests/test-review-evidence.sh compares every line up to the end marker) -->
| ツール | 起こし方 | 可否 |
| --- | --- | --- |
| Codex CLI | `codex exec -s read-only` | 可 |
| OpenCode 2.x | `opencode2 run --agent review` | 可 |
| Claude Code | Subagent with only `Read`, `Grep`, `Glob` | 可 |
| Grok | `grok -p --sandbox read-only` | 可 |
| Cursor | `cursor-agent -p --mode plan` / `cursor-agent -p --mode ask` | 不可 |
<!-- reader-table:end -->

表で「可」の起こし方だけを数える。Grok は `~/.grok`・`/tmp`・`/var/tmp` の外の folder から起こす（その 3 つの中では書ける。2026-12-11 に `--always-approve` の有無の両方で実測）。書き手が試験を流し、差分範囲・コマンド・生出力を読み手の prompt に載せる。その証跡で確かめられない主張は、書き手が測るべき質問として返す。`Findings` の件数には、証跡で確かめられる finding だけを数える。読み手への prompt は「答えの最後は `Status: unverified`。何も保存・配布していない」で終える。

ローカルの証跡 file には必須の 8 行を 1 つの塊として記録する。同じ vendor に切り替えた場合だけ 9 行目を加える。

```text
Review-Evidence: v1
Reviewer-Tool: codex | opencode | claude-code | grok
Reviewer-Model: <model>
Author-Model: <model | human | unknown>
Reviewed-Head: <40 桁の sha>
Reviewed-At: <ISO 8601>
Read-Only: <codex-sandbox=read-only | opencode-agent=review | claude-tools=Read,Grep,Glob | grok-sandbox=read-only>
Findings: critical=<n> high=<n> medium=<n> low=<n>
Same-Vendor-Reason: <同じ vendor に切り替えた理由を 1 行>
```

push 後は新しい head を読み直す。査読の本文（指摘と質問）は PR comment に書き、証跡は repository の種類で書き分ける（ADR-008 の表）: 非公開 = 塊の全体を PR に。公開の道具の repository（claude-code-skills・opencode・grift-cli）= 塊を PR に書き、`Reviewer-Model`・`Author-Model` は版や契約の名前を除いた系統（例 `glm`・`gpt`・`claude`）。全体は非公開の証跡の台帳に。道具の印を付けない公開の repository（corsweb2024・cloudia・griftai）= PR には `Reviewed-Head`・`Findings`・別の読み手が読んだ事・台帳の記録の id だけ。道具・vendor・model の名前は書かない。同じ vendor の fallback は、非公開以外では PR に `Reviewed-Head`・`Findings` と「同じ vendor の読み」を書き、`Same-Vendor-Reason` を含む全体は台帳に。台帳の置き場は未決（決まるまでは、保守する人が選んだ非公開の repository に置く）。PR に書く記録の id は記録の全体の SHA-256 で、置き場の repository や path は書かない。道具の印を付けない公開の repository では、同じ vendor の読みでも「別の読み手が読んだ事」と id を書く。系統は vendor 表の接頭辞（表に無い model は `unknown`、人が書いた変更は `human` のまま）。

集計には [`scripts/check-pr-reviews.sh`](../scripts/check-pr-reviews.sh) を手動で実行する。ローカルの証跡 file は `--evidence <file>` で渡す。同じ PR の投稿に file の SHA-256 と一致する `Review-Evidence-Id: <64 桁の小文字16進>` の行がある場合にだけ、その file の塊を集計対象にする。

## 禁止事項（ガイダンス）
- 状態ファイルの直接書き込みは避ける
- Codex MCPは使用せずCodex CLI経路を使う
- コンテキスト予算を意識して不要な大量読み込みを避ける

## レビューパイプライン（ガイダンス。マージ安全性はGitHub branch protectionが担保）
- ソースコード変更 → code-reviewer + 第二読者（書いた model と別の model。既定は別 vendor。ADR-008）
- CI/config/docs変更のみ → code-reviewer のみ
- docs/chore/ci ブランチ → 省略可

## エージェント一覧
planner, architect, tdd-guide, code-reviewer, security-reviewer, build-error-resolver, e2e-runner, refactor-cleaner, Explore, general-purpose/haiku

## 即時使用（指示不要）
複雑な機能→planner / コード作成後→code-reviewer / バグ修正→tdd-guide / ビルド失敗→build-error-resolver

## コンテキストウィンドウ管理
- 残り20%: 新規タスク禁止、完了に集中
- 残り10%: メモリ保存→継続セッション提案
- コンパクティング後: TaskListで状態確認して再開
