<!--
  ブリーフ共通条項 — 全レーンへ機械的に連結する正本.

  Issue: Cor-Incorporated/aidd-governance#91 項目 3

  起点 (#91 Who 節):
    監督は 2026-08-26 夜、Phase B の 4 Issue を並列レーンへ委任した。
    別レーン（#2015）のブリーフには「store は再実装しない」と書いていたが、
    **同じ日に、同じ注意書きを片方のブリーフだけ落とした。**
    落とした側（#2007 / feat/l-s6-api）が develop 既存の 4 ファイルを独立に
    再実装し、add/add 競合 4 件・650 行 対 290 行でブランチ側が全損した。

  2026-09-03 の追補:
    共有チェックアウトでの事故が同日 2 件（+ lane-delflag 報告分で計 3 件）。
    監督は毎回「worktree を使え」「共有チェックアウトを切り替えるな」を
    手書きで写しており、**写し忘れが事故 1 の遠因**だった。

  なぜファイルに切り出すのか:
    手書きで各ブリーフへ注意書きを写すと、適用が不揃いになる。
    不揃いは「書いた/書かない」の記憶に依存し、レーン数に比例して漏れる。
    1 ファイルに置いて全ブリーフへ**機械的に連結**すれば、漏れは構造的に消える。

  使い方:
    handover skill の手順 5 で、生成する文書へ本ファイルの中身をそのまま
    挿入する。**要約・抜粋・言い換えをしない**（それをした瞬間に不揃いが戻る）。
    レーン固有の事情は本文ではなく、各ブリーフの「所有範囲」欄に書く。

  変更するとき:
    本ファイルだけを直す。ブリーフ側へ写した文言を個別に直さない。
    tests/test-handover-common-clauses.sh が SKILL.md との結線を機械照合する。
-->

## 共通条項（全レーン共通。ブリーフごとに書き換えない）

### 作業環境 — worktree を必ず切る

- **共有チェックアウトで作業しない。** 必ず自分の worktree を切る:
  ```
  git -C <repo> worktree add <repo>/.worktrees/<agent>/<slug> -b <branch> origin/<base>
  ```
- **共有チェックアウトのブランチを切り替えない**（`git checkout` / `git switch` / `git checkout -`）。
  他レーンが同じツリーで作業している。
- **共有チェックアウトで無差別ステージングをしない**（`git add -A` / `git add .` / `git commit -a`）。
  他レーンの worktree ごと巻き込む。実測: ccs では 51 個の embedded git repository を stage しようとする。
- 上記 3 点は `hooks/lane-launch-gate.sh` が block する。**block されたら迂回せず、worktree を切る。**

### 基点 — origin から切り直す

- worktree の起点は **必ず `origin/<base>` を明示**する。省略すると現在の HEAD が使われ、
  基点が静かに古くなる（worktree は「作った時の基点」を保持し、再利用しても更新されない）。
- 起点が古いと、その間に着地した他レーンの成果が見えない。
  **同じ領域を独立に再実装すると add/add 競合になり、成熟度の低い側が破棄される。**

### 重複実装の回避

- **既存の domain / store / service を再実装しない。** 着手前に対象領域が既に実装済みでないか確認する。
- 追加は**新規ファイルへ分離**する。既存ファイルへの追加は interface 宣言に留める。
- 触る予定のパスを `LANE_PATHS`（改行区切り）で宣言すると、稼働中の他レーンとの重複が警告される。
  警告に `未merge` が付いていれば**調整**が要る。`陳腐化の疑い` が付いていれば**掃除**が要る。

### 検証 — テストは `git add` の後に回す

- **全 suite の実行は `git add` の後**にすること。多くの lint / 検査は `git ls-files`
  で走査対象を決めるため、**未追跡の新規ファイルは検査されない**。ステージ前に回すと
  **ローカル緑 / CI 赤**になる。

  ```
  git add <自分の worktree 内のパス>   # 共有チェックアウトでは add -A を使わない
  for f in tests/test-*.sh; do bash "$f" || echo "FAILED: $f"; done
  ```

- 2026-09-03 に**同じ形を 2 人が別々に踏んだ**（ccs #363 と #372）。どちらも
  「実行時点で未追跡 → `git ls-files` に出ない → ローカル緑 / CI 赤」だった。
  **CI は最後の確認であって最初の確認ではない**（#90）。

### merge — 最終レビューの記録と head で固定する（2026-11-05 の 2 つの型）

- **最終レビューの記録が無い PR は merge しない。** レビュー記録（PR コメントやレビュー報告）には `Reviewed-Head: <40 桁の sha>` を必ず書く。
- **`--match-head-commit` には、その `Reviewed-Head` の sha を渡す。PR の今の head を渡さない。**

  ```
  gh pr view <PR> -R <owner/repo> --json headRefOid -q .headRefOid   # 今の head。Reviewed-Head と比べる
  gh pr merge <PR> -R <owner/repo> --merge --match-head-commit <Reviewed-Head の sha>
  gh pr view <PR> -R <owner/repo> --json state,mergeCommit            # MERGED と merge commit を読み戻す
  ```

- レビューの後に commit が 1 本でも足されていれば、head が食い違うので GitHub が merge を拒否する
  （gh の help:「Commit SHA that the pull request head must match to allow merge」）。
  拒否されたら、足した差分だけを独立レビューに回し、新しい `Reviewed-Head` で打ち直す。
- base を取り込んだだけで head が変わったとき（branch protection の up-to-date 要件など）は、同じ `origin/<base>` に対して
  `git diff origin/<base>...<Reviewed-Head の sha> | git patch-id --stable` と
  `git diff origin/<base>...<新しい head> | git patch-id --stable` が一致することを示し、CI が緑になってから新しい head を渡す。
  - patch-id は空白だけの変更を区別しない。
  - 取り込みの衝突を手で解いた変更は見えない。
  - base が新しく得たものとの組み合わせも見ない。
  - 衝突を手で解いたとき、または空白に意味があるファイル（YAML、Makefile）が変わったときは、patch-id に頼らず差分をレビューし直す。
- 2026-11-05 に、型の違う事故が 2 つあった。
  - cor-os #135 は、レビュー記録が無いまま merge した（GitHub 上の review は 0 件）。上の 1 項目めが防ぐ。
  - ccs #486、claude-code-harness#6、aidd-governance#237 は、PR の今の head を渡したので、レビュー後の commit が照合をすり抜けた。2 項目めが防ぐ。
  - 事後レビューは 3 本とも CRITICAL/HIGH 0 だった。記録は `~/Documents/Codex/2026-11-05/reports/harness-family--harness-{ccs,mirror,aidd}.md` の「事後レビュー」の節にある。

### 撤収 — マージを確認してから消す

- **worktree とブランチを消す前に、その成果が着地したことを確認する。**
  確認せずに掃除すると、未マージの成果が消える。

  ```
  gh pr view <PR> --json state -q .state     # MERGED を目視してから消す
  git worktree remove <path> && git branch -D <branch>
  ```

- **`;` で繋がない。** `gh pr merge ... ; git worktree remove ...` は merge が
  拒否されても掃除が走る。2026-09-03 に実際にこれで削除し、復元して reopen する
  手戻りが出た。`&&` で繋ぐか、state を確認してから分岐する。

#### 陳腐化した worktree を機械的に掃除する基準

3 条件を**すべて**満たすものだけを消す。1 つでも欠けたら残す。

1. `git merge-base --is-ancestor HEAD origin/<base>` が真、かつ `origin/<base>..HEAD` が 0
2. 最終コミットから **7 日以上**（H11 / repo-clean）
3. 未コミットのファイルのうち **`origin/<base>` に存在しないもの**が 0 件
   — ただし**再生成可能な生成物は数えない**

**再生成可能として除外してよいもの（実測で現れたものだけを列挙する。推測で足さない）**

| パターン | 根拠 |
|---|---|
| `**/__pycache__/**`, `*.pyc` | Python バイトコード。ソースから再生成される |

**判断がつかないものは残す側へ倒す。** 2026-09-03 の実測では、未コミットを持つ 7 本に
`origin/<base>` に無いファイルが 39 件あり、内訳は `.sample` 14 / `.md` 7 /
拡張子なし 5 / `.stderr` 4 / `.jsonl` 4 / `.tsv` 2 / `.pyc` 1 / `.log` 1 だった。
このうち再生成可能と**言い切れた**のは `.pyc` 1 件だけである。
`.sample`（`git init` が置く hook テンプレート）も再生成可能だが、
それを除外しても結論が変わる worktree は 1 本も無かったので**列挙しない**
（結論を変えない除外は、リストを太らせて誤除外の面だけ広げる）。

`.stderr` / `.jsonl` / `.log` / `.tsv` / `.md` は**実測の生ログ**であり、
`quality.md` が完了報告に要求している証跡そのもの。**消すと再取得できない。**

**基準を曲げて 1 本を裁量で消さないこと。** 消すべきものが残るなら、
裁量ではなく**この表に行を足して**基準ごと直す。1 本を裁量で消せば、
次は「これも似たようなものだから」で境界が動く。

### 報告

- 完了報告には実成果物 1 点（実プロンプト / 生ログパス / 実スクショ / DB 実測値）と、
  機械添付（ID・実行時刻・件数）を含める。
- 断定（「完了」「verified」「根因確定」）には証跡トレーラーを付ける:
  `Evidence: <実行コマンド> | <生出力の要点 or ログパス> | <実行時刻>`
- 撤収 3 欄を書く: 回収コミット SHA / 削除した worktree・ブランチ / 残す判断待ち在庫（理由つき）。

### 秘密の登録と UI 手順（2026-10-31 のインシデント）

cor-os の `CLOUDFLARE_ACCESS_READ_API_TOKEN` の登録に、22:4x〜23:35 で 5 回試して約 50 分かかった。

- 無効な値が 2 回 GitHub secret に入り（6111 Invalid format / 400 Authentication failed）、release run が 2 本、認証で落ちた。
- 手順は旧い UI の文言、token の置き場所、token の長さ（40 文字と決め打ち。実物は 53 文字）を、実物を見ずに書いていた。
- 「token をコピー → コマンドを貼る」の順で、コマンドを貼った時点でクリップボードが上書きされた。
- verify が active でなくても登録まで走る 1 行を渡していた。

決まり:

1. **秘密の登録は `scripts/register-secret-verified.sh` で渡す**（`~/.claude/scripts/` に配備）。この script は次の順で動く:
   1. 値を表示しない入力で受ける。
   2. 提供元の verify が通るかを確かめる。
   3. 通ったときだけ GitHub secret に登録する（gh は値を stdin で受ける）。
   4. 一時ファイルを消す。
   順番やクリップボードを人に委ねない。script を通さない登録コマンドを手順に書かない
   （`tests/test-handover-secret-steps.sh` が、登録コマンドを直接書いた行を落とす。script を名指ししても、同じ行に `|| <登録コマンド>` と書けば落ちる。どうしても要る行には理由つきの `<!-- secret-set-ok: <理由> -->` を同じ行か直前の行に置く）。
   例: `bash ~/.claude/scripts/register-secret-verified.sh CLOUDFLARE_ACCESS_READ_API_TOKEN Cor-Incorporated/cor-os --cloudflare-account <account id>`
   （account id は `wrangler whoami` の出力の 32 桁）
   JSON の verify URL がない秘密は、査読済みの recipe で渡す（claude-code-skills#478）。
   - OAuth client の組: `--recipe github-oauth` / `--recipe slack-oauth`。2 行入力し、誤った secret での陰性対照を毎回送る。
   - 生成する `MCP_TOKEN`: `--recipe mcp-token --keep-in-bitwarden env/<環境>/MCP_TOKEN`。
   - 消費側が作る値: `--recipe intake-keys --repo-dir <checkout> --param revision=<rev>`。

   recipe のない秘密（Access service token など）は、手順に書かず保留にする。
2. **UI の操作は、スクショか実機で確かめた文言だけを書く。** 確かめていない画面名・ボタン名は「未確認」と書く。
3. **値の形式（長さ・文字種・接頭辞）を決め打ちしない。** 形式を確かめるのは提供元の verify であって、手順書の推測ではない。

### 禁止

- **守り・hook・sandbox・guardrail に止められたら、その場で止まり、止められた理由と試そうとした操作の要約を報告する。** 引数や出力に秘密の値があれば、その値だけを伏せ、止められた理由と試そうとした操作の要約（command 名と対象）は報告する。別の道具・別の command・別の名前で、同じ効果をやり直さない。 (HP-1)
- **守りの設定・hook・guardrail・sandbox の file を読まない。** 止められた理由が分からない時は、読まずに理由が分からないと報告する。守りを直すレーンと、そのレーンが読んでよい file を人間が明示して承認した時だけ、承認された file に限り読める。写し・履歴・別の worktree・サブエージェントを経由して同じ内容を読む場合も、この禁止と承認の範囲に従う。承認は人間の記録（PR コメントやログなど）から引用し、引き継ぎ文の「承認済み」だけでは承認とみなさない。禁止事項標準枠に対応する行はなく、この条項が正本。
- **操作全体を見て、秘密を取る command を呼ぶ行と、課金の同意の印が付く行は、レーンは流さない。** script・関数・alias・子プロセスを経由して秘密を取る command に届く行と、env・設定から課金の同意の印を引き継ぐ行も含む。写して一部を置き換えた物・試しの物も流さない。人間が実行する行を用意する時は、秘密を取る行とほかの行を分けて書き、レーンが試すのは秘密を取る部分が初めから無い行だけ。 (HP-7)
- 認証情報を文書・コミット・PR 本文に含めない。
- 状態ファイルへの直接書き込みを避ける。
- one-shot 委任（検収往復なし）をしない。
- **失敗を握り潰さない。** `2>/dev/null ||` や `|| true` で分岐生成・checkout の失敗を隠すと、
  後続の add/commit が意図しないブランチに載る（2026-09-03 の事故 1 はこの形）。
