---
name: review-loop
description: CI green + claude-review LGTM まで自動ループ。push → CI待ち → 全レビューソースチェック → 修正 → 再push を繰り返す
user-invocable: true
argument-hint: "[PR番号] [--all-prs]"
allowed-tools: [Read, Edit, Write, Bash, Grep, Glob]
---

# /review-loop — CI + Review 自動修正ループ

PR の CI/CD が全てグリーンになり、かつ claude-review の指摘が全て解消されるまで自動的にループする。

## 使い方
```
/review-loop 218          # 単一PR
/review-loop --all-prs    # 全open PRをチェック
```

## ループの流れ

```
┌─────────────────────────────────────────────┐
│ 1. CI/CD チェック (gh pr checks)             │
│    ├─ FAIL → build-error-resolver で修正     │
│    └─ PASS → 次へ                           │
├─────────────────────────────────────────────┤
│ 2. レビュー全ソースチェック                    │
│    ├─ Source 1: /pulls/{pr}/reviews (body)   │
│    ├─ Source 2: /pulls/{pr}/comments (inline)│
│    ├─ Source 3: /issues/{pr}/comments (summary)│
│    └─ Source 4: Review-Evidence v1          │
├─────────────────────────────────────────────┤
│ 3. 指摘分類                                  │
│    ├─ MUST FIX → エージェントで並列修正       │
│    ├─ SHOULD FIX → エージェントで修正         │
│    └─ OBSERVATION → コメントのみ、修正不要     │
├─────────────────────────────────────────────┤
│ 4. 修正 commit & push                       │
│    └─ ステップ1に戻る                        │
├─────────────────────────────────────────────┤
│ 5. ALL GREEN + NO MUST/SHOULD FIX           │
│    → ✅ LGTM宣言、merge可能                  │
└─────────────────────────────────────────────┘
```

## 実行手順

<important if="running CI checks or diagnosing CI failures on a PR">

### Step 1: CI/CDステータス確認
```bash
gh pr checks {PR_NUMBER}
```
- 全て `pass` → Step 2 へ
- `fail` あり → 失敗ログを取得し、build-error-resolver エージェントで修正
- `pending` → 待機（最大10分）

</important>

<important if="collecting review comments from GitHub PR or checking review coverage">

### Step 2: 全レビューソースチェック
```bash
bash ~/.claude/scripts/check-pr-reviews.sh {PR_NUMBER}
```

このスクリプトは以下の3箇所の投稿を取得し、通常の指摘と Source 4 の Review-Evidence v1 を確認する。

1. `gh api repos/{owner}/{repo}/pulls/{pr}/reviews` — レビューbody
2. `gh api repos/{owner}/{repo}/pulls/{pr}/comments` — インラインコメント
3. `gh api repos/{owner}/{repo}/issues/{pr}/comments` — レビューサマリ（issue comments）

**重要**: `/issues/{pr}/comments` のレビューサマリを見落とさないこと！
claude-review は以下の3つの方法でコメントを残す:
- レビューbody（空のことが多い）
- インラインコメント（特定行への指摘）
- issue comment（全体サマリ、MUST FIX / SHOULD FIX の分類あり）

#### Source 4: Review-Evidence v1

3箇所の全ページを `gh api --paginate` で取得し、投稿者を問わず、塊を投稿ごとに検査する。塊の行は通常の指摘の集計から除外し、数えた証跡の critical・high・medium を MUST FIX に加える。公開リポジトリでは証跡の全項目をローカルに保存し、`--evidence <file>` で渡す。1ファイルを1投稿として扱う。通常ファイルで上限は 1 MiB。同じ PR の投稿にファイルの SHA-256 と一致する `Review-Evidence-Id: <64 桁の小文字16進>` の行がある場合にだけ、ファイルの塊を集計対象にする。複数ファイルを渡すときは `--evidence` を繰り返す。

```bash
bash ~/.claude/scripts/check-pr-reviews.sh {PR_NUMBER} --evidence <file> --require-evidence --json
```

集計行は `review-evidence counted=<n> rejected=<m>`。塊の書式と第二読者の条件は [ADR-008](../../docs/adr/008-second-reader-by-condition.md) を参照。`Reviewed-Head` は PR の head と40桁の小文字16進で完全一致し、`Read-Only` は `Reviewer-Tool` に対応する値を使う。モデル名は provider 接頭辞を外した後に空白のない名前を使い、大文字小文字を区別せずに比較する。

- 人が書いた変更は `Author-Model: human` を使い、レビュー側の vendor によらずモデル条件を満たす。
- モデルが書いた変更は書き手とレビュー側の vendor が判明していることが条件。別 vendor を使う。同じ vendor の別モデルを使う場合は、`Same-Vendor-Reason` と Claude Code のサブエージェント以外の適格な起動方法が必要。

取得エラーは失敗した API ごとに `review-evidence: fetch failed: <endpoint> (exit <n>)` と stderr に出る。取得や検査が不完全な場合は集計行に `incomplete=1` が付く。末尾の証跡判定行には、集計が0件なら `No second-reader evidence counted`、取得や検査が不完全なら `Second-reader evidence incomplete` が出る。`--json` は JSON 文書1つを stdout に、通常の行を stderr に出す。証跡が不完全な場合は `review_evidence.incomplete` が `true` になり、`review_evidence.error` に理由が入る。

- `--evidence` にファイルのパスを指定しなければ入力エラーで終了コードは `2`。
- `--latest-only` で古いレビューを検出した場合は `2`。MUST FIX が残る場合は `1`。
- 上記に該当せず、`--require-evidence` を付けて証跡が0件か不完全な場合は `3`。
- 上記に該当せず、`--evidence` に指定したファイルを読めない場合は入力エラーで `2`。

### Step 3: 最新レビューの指摘内容を取得
```bash
# 最新のレビューサマリ（最重要）
gh api "repos/{owner}/{repo}/issues/{pr}/comments" \
  --jq '[.[] | select(.user.login == "claude[bot]")] | last | .body'

# 最新pushのインラインコメント
gh api "repos/{owner}/{repo}/pulls/{pr}/comments" \
  --jq '[.[] | select(.user.login == "claude[bot]")] | last(5) | {path, line, body}'
```

</important>

<important if="processing review feedback and classifying review findings for a PR">

### Step 4: 指摘を分類して修正
- **MUST FIX / 🔴 / Bug**: 必ず修正。エージェントに委任可能
- **SHOULD FIX / 🟠**: 修正推奨。エージェントに委任可能
- **OBSERVATION / 🟡 / Minor / Nit**: 修正不要。次のPRで対応可

### Step 5: 修正 → commit → push → ループ
```bash
# 修正をコミット
git add -A && git commit -m "fix: address claude-review round N findings"
git push origin {branch}
```
→ Step 1 に戻る

</important>

<important if="determining whether a PR is ready to merge or declaring LGTM">

### Step 6: LGTM判定
以下の条件を全て満たした場合にLGTM:
- [ ] `gh pr checks` が全て pass
- [ ] 最新レビューサマリに MUST FIX が 0
- [ ] 最新インラインコメントに未対応の指摘が 0
- [ ] ruff format / gofmt / eslint がクリーン

</important>

## ルール
- **最大ループ回数**: 5回。5回で収束しない場合はユーザーに報告
- **エージェント活用**: 修正は必ずバックグラウンドエージェントに委任（コンパクティング回避）
- **並列修正**: 複数PRの修正は並列エージェントで実行
- **ruff/gofmt**: 修正commitの前に必ずフォーマッタを実行
- **レビュータイムスタンプ検証**: pushごとに最新レビューが最新pushより後であることを確認
