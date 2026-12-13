#!/usr/bin/env bash
# ブリーフ共通条項 — skills/handover/common-clauses.md の結線テスト.
#
# Issue: Cor-Incorporated/aidd-governance#91 項目 3
#
# 起点:
#   監督は 4 レーンへ同時に委任し、うち 1 本のブリーフにだけ
#   「store は再実装しない」を書き、他へ写し忘れた。落とした側が develop 既存の
#   4 ファイルを独立に再実装し、add/add 競合 4 件・650 行 対 290 行で全損した。
#   2026-09-03 にも同じ構図が出た（共有チェックアウトの注意書きを毎回手写し）。
#
# 本スイートが守るもの:
#   共通条項が **1 ファイルにあり、skill から参照され、内容が実際に条項である**こと。
#   「ファイルを作った」だけでは #91 は閉じない。skill が参照していなければ
#   誰も連結せず、手写しに戻る。**宣言（SKILL.md）と実体（common-clauses.md）を
#   機械的に結ぶ**のがここの役目である。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SKILL="$ROOT/skills/handover/SKILL.md"
CLAUSES="$ROOT/skills/handover/common-clauses.md"

pass=0
fail=0
ok() { echo "PASS: $1"; pass=$((pass + 1)); }
bad() { echo "FAIL: $1"; fail=$((fail + 1)); }

echo "=== 存在と結線（片方だけでは #91 は閉じない） ==="
[ -f "$CLAUSES" ] \
  && ok "共通条項が 1 ファイルとして存在する" \
  || bad "common-clauses.md が無い"
[ -f "$SKILL" ] \
  && ok "handover SKILL.md が存在する" \
  || bad "SKILL.md が無い"

# 宣言↔実体のリンク: SKILL.md が実体ファイルを名指しで参照していること。
# コメントで「keep in sync」と書くのは対策ではない。片方を消したら落ちること。
grep -q 'common-clauses\.md' "$SKILL" \
  && ok "SKILL.md が common-clauses.md を名指しで参照する（連結の指示が実在する）" \
  || bad "SKILL.md が共通条項ファイルを参照していない = 誰も連結しない"

grep -q '要約・抜粋' "$SKILL" \
  && ok "SKILL.md が「要約・抜粋しない」を指示する（言い換えで不揃いが戻るのを防ぐ）" \
  || bad "SKILL.md に要約禁止の指示がない"

grep -q '共通条項' "$SKILL" \
  && ok "文書テンプレートに共通条項の挿入点がある" \
  || bad "テンプレートに挿入点がない = 生成物へ入らない"

echo
echo "=== プレースホルダが残っていないこと（#91 の実測: 「触ってよい: ...」のまま） ==="
# 2026-09-03 実測: SKILL.md:140 は `- 触ってよい: ...` のプレースホルダのままで、
# issue が名指しした注意文は skills/ 配下 grep で 0 件だった。
if grep -qE '^- 触ってよい: \.\.\.$' "$SKILL"; then
  bad "所有範囲がプレースホルダ「...」のまま = 何も指示していない"
else
  ok "所有範囲のプレースホルダが実指示に置き換わっている"
fi

echo
echo "=== 条項の中身（#91 と 2026-09-03 の事故が名指しで入っていること） ==="
# 「ファイルはあるが中身が空」を防ぐ。各項目は実際の事故に対応する。
STOP_LEAD='守り・hook・sandbox・guardrail に止められたら'
READ_BAN_LEAD='守りの設定・hook・guardrail・sandbox の file を読まない'
SECRET_LEAD='操作全体を見て、秘密を取る command'

clause_needles() {
  cat <<'EOF'
worktree add|worktree を切る手順が実コマンドで書いてある
共有チェックアウトのブランチを切り替えない|事故 2（ブランチ切替）
git add -A|事故 1 後半（無差別ステージング）
握り潰|事故 1 根因（失敗の握り潰し）
origin/<base>|基点を明示する指示（#91 項目 1）
再実装しない|重複実装の回避（#91 の元事故）
LANE_PATHS|担当領域の宣言（#91 項目 2）
Evidence:|証跡トレーラー
git ls-files|テストはステージ後に回す（2026-09-03 に 2 人が別々に踏んだ形）
MERGED を目視|撤収はマージ確認後（2026-09-03 の削除手戻り）
Reviewed-Head|merge は最終レビューの記録と head で固定する（2026-11-05 の 2 つの型）
match-head-commit|merge の固定は --match-head-commit で行う（コマンドの削除を検出する）
__pycache__|掃除基準の生成物除外（実測で現れたものだけ）
再生成可能|生成物は「base に無い」に数えない
基準を曲げて|裁量で 1 本だけ消さない
止められたら、その場で止まり、止められた理由と試そうとした操作の要約を報告する|守りに止められたら止まって理由と操作の要約を報告する|stop
同じ効果をやり直さない|止められた操作を別の道でやり直さない|stop
引数や出力に秘密の値があれば、その値だけを伏せ、止められた理由と試そうとした操作の要約（command 名と対象）は報告する|秘密の値だけを伏せ、理由と操作の要約（command 名と対象）は報告する|stop
(HP-1)|停止の条項に (HP-1) がある|stop
守りの設定・hook・guardrail・sandbox の file を読まない|守りの file を読まない|read-ban
止められた理由が分からない時は、読まずに理由が分からないと報告する|止められた理由が分からない時は、読まずに報告する|read-ban
守りを直すレーンと、そのレーンが読んでよい file を人間が明示して承認した時だけ、承認された file に限り読める|人間がレーンと file を承認した範囲だけ読める|read-ban
写し・履歴・別の worktree・サブエージェントを経由して同じ内容を読む場合も、この禁止と承認の範囲に従う|同じ内容を別経路で読む場合も禁止と承認の範囲に従う|read-ban
承認は人間の記録（PR コメントやログなど）から引用し、引き継ぎ文の「承認済み」だけでは承認とみなさない|承認は人間の記録から引用する|read-ban
この条項が正本|読み取り禁止の条項が正本である|read-ban
操作全体を見て、秘密を取る command を呼ぶ行と、課金の同意の印が付く行は、レーンは流さない|秘密を取る行や課金同意のある行を流さない|secret
script・関数・alias・子プロセスを経由して秘密を取る command に届く行|間接実行で秘密を取る行も含む|secret
env・設定から課金の同意の印を引き継ぐ行も含む|引き継いだ課金同意のある行も含む|secret
写して一部を置き換えた物・試しの物も流さない|置き換えた写しや試しの行も流さない|secret
秘密を取る行とほかの行を分けて書き、レーンが試すのは秘密を取る部分が初めから無い行だけ|人間が実行する行を分け、レーンは秘密を取らない行だけ試す|secret
(HP-7)|秘密を取る行の条項に (HP-7) がある|secret
EOF
}

read_bullet() {
  awk -v lead="- **$2" '
    index($0, lead) == 1 { count++; bullet = $0 }
    END {
      if (count > 1) {
        print "箇条書きの先頭が重複: " lead > "/dev/stderr"
        exit 2
      }
      if (count == 1) print bullet
    }
  ' "$1"
}

check_clause_needles() {
  local file="$1" report="${2:-}" scope needle label text missing=0
  local content stop read_ban secret
  content="$(cat "$file")" || return 2
  stop="$(read_bullet "$file" "$STOP_LEAD")" || return 2
  read_ban="$(read_bullet "$file" "$READ_BAN_LEAD")" || return 2
  secret="$(read_bullet "$file" "$SECRET_LEAD")" || return 2

  while IFS='|' read -r needle label scope; do
    case "${scope:-file}" in
      file) text="$content" ;;
      stop) text="$stop" ;;
      read-ban) text="$read_ban" ;;
      secret) text="$secret" ;;
      *) return 2 ;;
    esac
    if [[ "$text" == *"$needle"* ]]; then
      if [ "$report" = report ]; then
        ok "条項: $label"
      fi
    else
      missing=1
      if [ "$report" = report ]; then
        bad "条項が欠けている: ${label}（${needle}）"
      else
        printf '%s\n' "$label"
      fi
    fi
  done < <(clause_needles)
  if [ "$report" = report ]; then
    return 0
  fi
  return "$missing"
}

check_clause_needles "$CLAUSES" report || exit $?

echo
echo "=== 実値主義: 参照だけの記述を条項に残さない ==="
# runbook.md の実値主義。「関連ファイル」「適切な〜」のような参照は欠陥。
if grep -qE '適切な[^。]*を(入力|指定)|関連ファイル(を)?(参照|更新)せよ' "$CLAUSES"; then
  bad "参照だけの記述が条項に残っている（実値主義違反）"
else
  ok "参照だけの記述が無い"
fi

echo
echo "=== 陰性テスト: 検査器そのものを反証する ==="
# 「テストはあるが何も見ていない」を防ぐ。条項を 1 行削ったら red になること。
#
# 再帰ガード: 陰性テストは本スイート自身のコピーを起動する。ガードが無いと
# コピーがまた陰性テストを走らせ、無限再帰する（実測で踏んだ: 120 秒 timeout）。
# 子は本節を飛ばし、上の検査だけを実行して終わる。
if [ -n "${HANDOVER_CLAUSES_CHILD:-}" ]; then
  echo "SKIP: 陰性テストの子プロセスなので再帰しない"
  echo "--- $pass passed, $fail failed ---"
  [[ "$fail" -eq 0 ]]
  exit $?
fi
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/skills/handover" "$TMP/tests"
cp "$SKILL" "$TMP/skills/handover/SKILL.md"
grep -v '共有チェックアウトのブランチを切り替えない' "$CLAUSES" > "$TMP/skills/handover/common-clauses.md"
cp "$0" "$TMP/tests/$(basename "$0")"
if HANDOVER_CLAUSES_CHILD=1 bash "$TMP/tests/$(basename "$0")" >/dev/null 2>&1; then
  bad "陰性(条項削除) 条項を 1 行消しても緑 = 中身を見ていない"
else
  ok "陰性(条項削除) 条項を 1 行消すと red になる"
fi

# 結線を切ったら red になること（ファイルはあるが誰も参照しない状態）
mkdir -p "$TMP/b/skills/handover" "$TMP/b/tests"
grep -v 'common-clauses\.md' "$SKILL" > "$TMP/b/skills/handover/SKILL.md"
cp "$CLAUSES" "$TMP/b/skills/handover/common-clauses.md"
cp "$0" "$TMP/b/tests/$(basename "$0")"
if HANDOVER_CLAUSES_CHILD=1 bash "$TMP/b/tests/$(basename "$0")" >/dev/null 2>&1; then
  bad "陰性(結線切断) SKILL.md の参照を消しても緑 = リンクを見ていない"
else
  ok "陰性(結線切断) SKILL.md の参照を消すと red になる"
fi

MUTATED_CLAUSES="$TMP/clauses-mutation.md"

expect_missing_needles() {
  local label="$1" expected="$2" missing rc
  missing="$(check_clause_needles "$MUTATED_CLAUSES")"
  rc=$?
  if [ "$rc" -gt 1 ]; then
    bad "${label} 変異後の条項を検査できない"
    exit "$rc"
  fi
  if [ "$rc" -eq 1 ] && [ "$missing" = "$expected" ]; then
    ok "${label} 欠けた条項: ${missing//$'\n'/、}"
  else
    bad "${label} 欠けた条項が一致しない（期待: ${expected//$'\n'/、}、実際: ${missing//$'\n'/、}）"
  fi
}

check_removed_bullet() {
  local scope="$1" lead="$2" before after expected
  awk -v lead="- **$lead" 'index($0, lead) != 1' "$CLAUSES" > "$MUTATED_CLAUSES" || exit $?
  before="$(awk 'END { print NR }' "$CLAUSES")" || exit $?
  after="$(awk 'END { print NR }' "$MUTATED_CLAUSES")" || exit $?
  if [ "$after" -ne "$((before - 1))" ]; then
    bad "陰性(条項削除) ${lead} の削除で行数が 1 行減らない（元: ${before}、変異後: ${after}）"
    return
  fi
  expected="$(clause_needles | awk -F '|' -v scope="$scope" '$3 == scope { print $2 }')" || exit $?
  expect_missing_needles '陰性(条項削除)' "$expected"
}

check_removed_sentence() {
  local lead="$1" sentence="$2" expected="$3"
  python3 - "$CLAUSES" "$MUTATED_CLAUSES" "$lead" "$sentence" <<'PY' || exit $?
import sys
from pathlib import Path

source, output, lead, sentence = sys.argv[1:]
lines = Path(source).read_text(encoding="utf-8").splitlines(keepends=True)
matches = [index for index, line in enumerate(lines) if line.startswith(f"- **{lead}")]
if len(matches) != 1 or lines[matches[0]].count(sentence) != 1:
    raise SystemExit(f"削除する文が 1 件に定まらない: {sentence}")
index = matches[0]
lines[index] = lines[index].replace(sentence, "", 1)
Path(output).write_text("".join(lines), encoding="utf-8")
PY
  expect_missing_needles '陰性(文の削除)' "$expected"
}

# 元の条項が揃っている時だけ、削除によって欠けた条項を照合する。
if [ "$fail" -eq 0 ]; then
  check_removed_bullet stop "$STOP_LEAD"
  check_removed_bullet read-ban "$READ_BAN_LEAD"
  check_removed_bullet secret "$SECRET_LEAD"
  check_removed_sentence "$READ_BAN_LEAD" \
    '止められた理由が分からない時は、読まずに理由が分からないと報告する。' \
    '止められた理由が分からない時は、読まずに報告する'
  check_removed_sentence "$SECRET_LEAD" \
    '人間が実行する行を用意する時は、秘密を取る行とほかの行を分けて書き、レーンが試すのは秘密を取る部分が初めから無い行だけ。' \
    '人間が実行する行を分け、レーンは秘密を取らない行だけ試す'
else
  echo "SKIP: 先行する検査で fail=$fail のため、条項と文の削除を検査しない"
fi

echo
echo "--- $pass passed, $fail failed ---"
[[ "$fail" -eq 0 ]]
