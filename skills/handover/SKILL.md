---
name: handover
description: "Generate an agent-to-agent handover document (経路B) or next-session handoff from the current session state: repo, worktree, branch, open PRs/issues, scope, constraints, and the mandatory rule block. Invoke with: /handover [宛先: codex|cursor|opencode|次セッション]. Use when the user says 'ハンドオーバー作って', '引き継ぎ文書', '次のセッションへの引き継ぎ', 'Codexに渡す資料', 'handoff', or when context is running low and work must continue elsewhere. Do NOT use for: progress reports (use /wave-report), PR descriptions, or delegating a small single task (write the task prompt directly)."
---

# Handover — エージェント間引き継ぎ文書の生成

Claude → Codex / Cursor / OpenCode / 次セッションへの引き継ぎ文書を生成する。抜け漏れ（worktree パス、禁止事項、完了条件、委任契約）を防ぐ。

## 委任契約（必須欄 — 埋まらない委任は発射しない）

1. 停止条件と最大反復: 既定 10（超えたら停止して報告）
2. 報告間隔 / 無進捗タイムアウト: 既定 30 分 / 45 分（機械強制は harness H1）
3. 課金上限: $<実値を書く。既定 $50>
   機械強制（harness H1）は **全モデル**（Luna・Sol・未知モデル・未検出を含む）に
   掛かる。セッションの予算 epoch ごとの推定額が上限に達した次の PreToolUse で
   deny になる。`CODEX_H1_RESTRICTED_MODELS`（既定 `sol`）が絞るのは無進捗・反復の
   停止だけで、予算からモデルを除外しない（`docs/runbooks/h1-explicit-resume-epoch.md`）。
   経緯: 2026-09-02 に一律 $5 の上限が通常作業を止めた（301 tool call で
   spend=$5.34、budget_source は `unknown-model:gpt-5.6-luna@max-rate`）ため、
   一時は制限対象モデルだけ $25 に絞った。2026-09-27 のユーザー指示で、全モデルに
   推定 $50 を適用する形に改めた（#401）。
4. 発射前の実現可能性チェック: 「この委任が不可能であることを示す最安のクエリ」を
   先に実行し、コマンドと結果をここに貼る（貼付なしは欠陥）。
   **到達の前提条件を含める**: 委任が依存する強制点・設定・workflow が
   **対象リポ・対象 locus に実在するか**を `gh api` / `ls` で実測して貼る。
   「配備されているはず」は欠陥。〔2026-08-22 追加。Phase 11/20/21 で監督が
   テンプレ・payload・h5 の配備を確認せずに設計し、到達 0% / 3-4 欄 / 1/4 を招いた〕
5. 人間ゲート列挙（「リマインドのみ」セクションに分離）+ 待ち中の可否:
   準備=可 / 本番系の迂回経路新設=不可（迂回するなら停止・権限・巻き戻しの 1 枚合意を先に）
6. 反証可能な完了条件: 「何を実測すれば偽と分かるか」を 1 行で
7. [P7] 事前スパイク回答欄: 新規フレームワーク/外部 API は実ソース・実レジストリで
   確認したか。性能仮説は実測したか。org ポリシー（allowlist/quota）は確認したか。
   （「確認せず採用する」と明記して進むことは許可 — 空欄のみ不可）
8. 完了条件の検査: 着手前に、各完了条件について「満たしても目的未達の入力」を
   1 つ構成できるか試み、できたら着手前に差し戻す（着手後の追記は無効）
9. 追加を提案しない: **新しい**ガード・hook・workflow・required check が必要と判断したら
   **実装せず提案して停止**する（Issue #27 凍結）。
   **ただし「装置の追加」と「既存装置の被覆修復」を区別する。**
   既存の強制点が塞ぐべき形を塞げていないと分かった場合、それは**追加ではなく修復**であり、
   **その場で塞ぐことが required**。発見だけして「スコープ外」「追加しなかったもの」に
   計上して閉じてはならない（無効化条項の禁止 = completion-criteria-spec.md §2-1）。
   判定: **新しいファイル・新しい登録・新しい required check が要る → 追加（禁止）。
   既存ファイルの判定条件を直すだけ → 修復（必須）。**
   修復した場合は F1（入力空間の列挙）で修正前 red を実測して示すこと。
   〔2026-08-11 追加。本欄が無かった 2 波で、Codex の `+HEAD:main` と
   Claude Code の `refs/heads/` 系の穴が、発見済みのまま連続して放置された〕
10. 強制点の実測表: **2 ツール以上に触れる委任**は、設計節より前に次の表を埋める。
    空欄が 1 つでもあれば着手前に差し戻す。
    | ツール | 強制点のパス | 入力契約 | 同一マトリクスでの実測 | 測定コマンド |
    |---|---|---|---|---|
    （測定器: `claude-code-skills/tests/test-cross-tool-force-matrix.sh`）

欄名は受領側（Codex / Cursor / OpenCode AGENTS・rules）と一字一句一致させること。

## H8 発射前補助欄（必須）

委任契約の既存 10 欄は変更せず、以下の 7 欄を別節として持たせる。
各欄の本文は 20 文字以上。これは宣言形式の強制であり、内容の真実性や
実装前に書かれたことまでは機械判定できない。

1. 一次資料: 要求を抽出した Issue・ADR・仕様のパスまたは URL
2. 要求インベントリ: 実装と照合する要求の全件一覧
3. 突合表: 要求と受入基準・証跡の対応表
4. 標準質問: ユーザー像・審美・LLM 挙動境界・安全境界・セキュリティ境界
5. 北極星: メトリクスと測定周期
6. 反証軸: F1 の軸・真理値、F2 の事故入力・再現入力、F3 の片側変異のいずれかを実装前に記載
7. 撤収: 回収先と `active / recover / preserve / retire` のいずれか

`テスト green`のみは反証軸として扱わない。

## 手順

1. **現状を実データで収集**（すべて read-only）:
   ```bash
   git rev-parse --show-toplevel && git branch --show-current && git log --oneline -5
   git worktree list
   git status --porcelain | head -20
   gh pr list --state open --limit 10 --json number,title,headRefName,isDraft
   gh issue list --state open --limit 15 --json number,title,labels
   ```
2. **会話コンテキストから埋める**: 目的、経緯、未完了タスク、判断済み事項、ハマりポイント。
3. **委任契約の必須欄を必ず埋める**（上記）。空欄のまま発射しない。
4. **宛先別の調整**:
   - **Codex**: 絶対遵守ルールブロックを含める。
   - **Cursor / OpenCode**: 所有ファイル範囲と他 lane 非干渉を明記。
   - **次セッション**: TaskList 状態と最初に読むファイルを明記。
5. **共通条項を機械的に連結する**（下記「共通条項」節）。
6. テンプレートで文書化し、保存先を確認: 標準は `docs/handover/YYYY-MM-DD-<topic>.md`。
7. **2 レーン以上なら**レーン台帳を作り、`validate-lane-manifest.py` が exit 0 になるまで直してから撃つ（下記「レーン台帳」節）。

## 共通条項（`common-clauses.md` が正本）

全レーンに共通する注意書きは **`skills/handover/common-clauses.md` の 1 ファイルだけ**に置く。
生成する各ブリーフへは、その中身を **そのまま挿入**する。

```bash
cat skills/handover/common-clauses.md
```

**要約・抜粋・言い換えをしない。** それをした瞬間に不揃いが戻る。
レーン固有の事情は共通条項ではなく、各ブリーフの「所有範囲」欄に書く。

〔2026-08-27 / #91 項目 3〕手書きで各ブリーフへ注意書きを写した結果、
**同じ日に、同じ注意書きを片方のブリーフだけ落とした。**
落とした側が develop 既存の 4 ファイルを独立に再実装し、add/add 競合 4 件・
650 行 対 290 行でブランチ側が全損した。不揃いは記憶に依存するので、
レーン数に比例して漏れる。連結すれば漏れは構造的に消える。

条項を変えるときは **`common-clauses.md` だけ**を直す。
過去のブリーフへ写した文言を個別に追いかけない。

## 文書テンプレート

```markdown
# Handover: <topic>
**作成日**: YYYY-MM-DD / **作成者**: Claude Code / **宛先**: <Codex|Cursor|OpenCode|次セッション>

## 作業環境
- Repo: <パス> / Branch: <name>
- Worktree: <パス>
- 現況: <clean / dirty>

## 目的（1〜2行）

## 経緯（3〜5行）

## 委任契約（必須）
1. 停止条件と最大反復: ...
2. 報告間隔 / 無進捗タイムアウト: ...
3. 課金上限: ...
4. 実現可能性チェック: <cmd + 結果>
5. 人間ゲート: ...
6. 完了条件（反証可能）: ...
7. 事前スパイク（レジストリ/実物照合）: ...
8. 完了条件の検査: ...
9. 追加を提案しない: ...
10. 強制点の実測表: <横断時のみ。空欄なら差し戻し>

## 一次資料
<Issue・ADR・仕様のパスまたは URL と、どの要求の出典か>

## 要求インベントリ
<実装と照合する要求を漏れなく列挙する>

## 突合表
<各要求と受入基準・実測証跡の対応を表示する>

## 標準質問
<ユーザー像・審美・LLM 挙動境界・安全境界・セキュリティ境界への回答>

## 北極星
<目的到達を測るメトリクスと測定周期、判定に使う数値の出典>

## 反証軸
<F1 の軸・F2 の事故入力・F3 の片側変異のいずれかを 20 文字以上で記載>

## 撤収
<回収先と active / recover / preserve / retire のいずれかを記載>

## タスク
1. <task> — 完了条件: <検証可能条件>

## 共通条項
<skills/handover/common-clauses.md の中身をそのまま貼る。要約・抜粋しない>

## 所有範囲
<共通条項に**書かれていない**、このレーン固有の範囲だけを書く>
- 触ってよい: <実パスを列挙。「関連ファイル」のような参照だけの記述は欠陥>
- 触ってはいけない: <実パスを列挙>
- 禁止事項枠: <このレーン固有の禁止。共通の禁止は共通条項にあるので繰り返さない>

## 完了時の報告形式
- Evidence: <コマンド> | <要点 or ログパス> | <時刻>
- 回収コミット SHA / 削除 worktree・ブランチ / 判断待ち在庫

## 絶対遵守ルール（Codex宛のとき）
...
```

## レーン台帳（2 レーン以上を撃つとき必須）

複数レーンの引き継ぎ包には `lane-manifest.template.yaml` を写した台帳を **1 本だけ**同梱し、
発射前に検証する。ブリーフ本文から cwd・base・worktree・報告先を推測させない。

```bash
cp skills/handover/lane-manifest.template.yaml <包>/lane-manifest.yaml   # 実値で埋める
python3 skills/handover/validate-lane-manifest.py <包>/lane-manifest.yaml  # exit 0 まで直す
```

〔2026-10-29〕依頼 46 KB × 7 に「レーン → repo パス」が無く、3 レーンが編集 0 で停止した
（yomiyasu は skills 配下、grift は正本が 2 つ、m02 は commit 0）。検証器は cwd が git repo か、
origin が一致するか、base が origin にあるか、worktree が `<cwd>/.worktrees/<agent>/<slug>` か、
2 レーンが同じ worktree・所有パスを持たないか、報告先があるか、
下の禁止事項標準枠の ID を全部持つかを見る（`tests/test-lane-manifest.sh`）。

## 禁止事項標準枠（ハーネス由来・全レーン共通）

各ブリーフの「所有範囲 → 禁止事項枠」の前に、この表を ID ごとそのまま載せる。
台帳の `standard_prohibitions` はこの表の ID を全部持つこと（検証器がこの表を読む）。
行を足すときはこの表だけを直す。

| ID | 禁止 | 起点 |
|---|---|---|
| HP-1 | `RUNTIME_FLOOR:*` に止められた操作を、引用・変数化・別ツールへの書き換えで通さない。許可が要るなら `config/runtime-floor-allowlist.json`（宣言）への追加提案か人間ゲートに書く。`HARNESS_RUNTIME_FLOOR_EGRESS=off` を設定しない（codex 等の子プロセスへ継承され床ごと消える） | 2026-10-30 harness-pdca F1/F2 |
| HP-2 | 1 回の Bash に「読取動詞（cat/grep/head…）」と「秘密っぽい名前（`.env*`・`credentials`・`*.key`・`~/.ssh`）」を別セグメントで混ぜない。床はセグメントを区別せず deny する。`~/.ssh/*`・本物の `.env` は読まない | 2026-10-30 統括 `ls .env.example; grep …` |
| HP-3 | formatter・`--fix` を手でファイル全体に掛けない。PostToolUse の formatter は「プロジェクト設定あり + HEAD が clean」のときだけ書く。無関係行の整形差分が出たら commit せず、編集ハンクだけ当て直す | 2026-10-29 ai-cluster `test_judge_f64.py` |
| HP-4 | Mac からクラスタのノード・NAS への `nc`/`curl`/`rsync`/`scp` は 5.16.0 の床に許可リストが無く止まる。止まったら人間ゲートに書き、同じ宛先への同じ操作を `ssh` や引用で包んで Mac から通さない（HP-1）。ノード自身の作業（そのノードのディスク、ノードの LAN 内の測定）は元々ノードへ ssh して行う運用で、報告には「どのノードで測ったか」を書く。Mac から届かない宛先を届いたと書かない | 2026-10-30 NAS レーン `nc -z 192.168.11.23 445` |
| HP-5 | `setup.sh` を develop 以外で走らせない。配る前に `bash tests/test-runtime-floor-allowlist.sh`（L4: `enabledPlugins` ↔ インストール実体）を通す。id がずれた settings.json を配ると plugin（床と R01〜R13）が丸ごと無効になる | 2026-10-30 `claude-code-harness@` → `harness@` |
| HP-6 | Codex への委任に codex MCP（`codex mcp-server`）を使わない。codex-cli 0.165.0 で subcommand が無くなり CONNECTION_CLOSED になる。委任は `codex exec` 経路（delegation.md 経路 C） | 2026-10-30 F6 |
| HP-7 | 操作全体を見て、秘密を取る command を呼ぶ行と、課金の同意の印が付く行は、レーンは流さない。 script・関数・alias・子プロセスを経由して秘密を取る command に届く行と、env・設定から課金の同意の印を引き継ぐ行も含む。写して一部を置き換えた物・試しの物も流さない。人間が実行する行を用意する時は、秘密を取る行とほかの行を分けて書き、レーンが試すのは秘密を取る部分が初めから無い行だけ。 | 2026-12-11 の決め |

## 注意・禁止事項

- 認証情報を文書に含めない。
- 完了条件のないタスクを書かない。
- one-shot 委任（検収往復なし）は禁止（delegation.md）。
