#!/usr/bin/env bash
# skills/handover/validate-lane-manifest.py の検査。
#
# 起点 (2026-10-29): 7 本の依頼に「レーン → repo パス」が無く、3 レーンが編集 0 で停止。
# 台帳が「撃てる」ことを、実際の git repo と bare origin で確かめる。
#
# 反証可能性: 正しい台帳から 1 点だけ壊した写し 6 本が、それぞれ該当する理由で red になる。
# 標準枠は SKILL.md の表と台帳の両側から 1 件落として red を見る (宣言 ↔ 検証器のリンク)。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
V="$ROOT/skills/handover/validate-lane-manifest.py"
SKILL="$ROOT/skills/handover/SKILL.md"

pass=0
fail=0
ok() { echo "PASS: $1"; pass=$((pass + 1)); }
bad() { echo "FAIL: $1"; echo "    $2"; fail=$((fail + 1)); }

SB="$(mktemp -d)"
trap 'rm -rf "$SB"' EXIT

git init -q --bare "$SB/origin.git"
git init -q -b develop "$SB/repo"
git -C "$SB/repo" config user.email t@example.invalid
git -C "$SB/repo" config user.name t
git -C "$SB/repo" commit -q --allow-empty -m init
git -C "$SB/repo" remote add origin "$SB/origin.git"
git -C "$SB/repo" push -q origin develop
git -C "$SB/repo" fetch -q origin
mkdir -p "$SB/reports"

skill_ids() {
  python3 - "$1" <<'PY'
import json, re, sys
from pathlib import Path

ids = re.findall(r"^\|\s*(HP-\d+)\s*\|", Path(sys.argv[1]).read_text(), re.M)
print(json.dumps(sorted(set(ids))))
PY
}
IDS="$(skill_ids "$SKILL")"

write_manifest() { # $1 = out path, $2 = python expression applied to manifest m
  python3 - "$1" "$SB" "$IDS" "$2" <<'PY'
import json, sys
out, sb, ids, mutate = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), sys.argv[4]
lane = lambda topic, slug, owns: {
    "topic": topic, "cwd": f"{sb}/repo", "origin": f"{sb}/origin.git", "base": "develop",
    "worktree": f"{sb}/repo/.worktrees/claude/{slug}", "branch": f"feat/{slug}",
    "commit_allowed": True, "report_to": f"{sb}/reports/{topic}.md", "owns": owns,
}
m = {"schema": "lane-manifest.v1", "standard_prohibitions": ids,
     "lanes": [lane("a", "lane-a", ["src/a/"]), lane("b", "lane-b", ["src/b/"])]}
exec(mutate)
json.dump(m, open(out, "w"))
PY
}

run() { python3 "$V" "$1" "${2:-$SKILL}" 2>&1; }

write_manifest "$SB/good.json" "pass"
out="$(run "$SB/good.json")"; rc=$?
[[ $rc -eq 0 ]] && ok "a complete 2-lane manifest validates: $out" || bad "good manifest" "$out"

case_red() { # $1 = name, $2 = mutation, $3 = expected substring
  write_manifest "$SB/m.json" "$2"
  local out rc
  out="$(run "$SB/m.json")"; rc=$?
  if [[ $rc -ne 0 && "$out" == *"$3"* ]]; then ok "$1 → red ($3)"; else bad "$1" "rc=$rc out=$out"; fi
}

case_red "cwd is not a repo" 'm["lanes"][0]["cwd"]=sb+"/nope"' "is not a git repository"
case_red "origin mismatch" 'm["lanes"][0]["origin"]="git@github.com:x/other.git"' "origin declared"
case_red "base missing on origin" 'm["lanes"][1]["base"]="release"' "base origin/release not found"
case_red "worktree outside <cwd>/.worktrees" 'm["lanes"][0]["worktree"]=sb+"/repo-lane-a"' "is not <cwd>/.worktrees"
case_red "two lanes share a worktree" 'm["lanes"][1]["worktree"]=m["lanes"][0]["worktree"]' "is also used by"
case_red "overlapping ownership" 'm["lanes"][1]["owns"]=["src/a/sub/"]' "in the same repo"
case_red "worktree none but commits allowed" 'm["lanes"][0]["worktree"]="none"' "requires commit_allowed: false"
case_red "missing report dir" 'm["lanes"][0]["report_to"]=sb+"/no-such-dir/r.md"' "report_to directory"
case_red "owns given as a string" 'm["lanes"][0]["owns"]="src/a/"' "owns must be a list"
case_red "origin with a token is redacted in the message" 'm["lanes"][0]["origin"]="https://bot:ghp_SECRET@github.com/x/y.git"' "***@github.com"
case_red "owns '.' overlaps every other lane" 'm["lanes"][0]["owns"]=["."]' "in the same repo"
case_red "owns './src/b' overlaps 'src/b/'" 'm["lanes"][0]["owns"]=["./src/b"]' "in the same repo"
case_red "two lanes share a topic" 'm["lanes"][1]["topic"]="a"' "topic is used by more than one lane"
case_red "two lanes write the same report" 'm["lanes"][1]["report_to"]=m["lanes"][0]["report_to"]' "is also written by"
case_red "a list-valued topic is reported, not a crash" 'm["lanes"][0]["topic"]=["a"]' "topic must be a non-empty string"
case_red "a lane that is not a mapping" 'm["lanes"].append("oops")' "must be a mapping"
a_list() { printf '[1,2]' >"$SB/list.json"; python3 "$V" "$SB/list.json" "$SKILL" 2>&1; }
out="$(a_list)"; rc=$?
[[ $rc -eq 1 && "$out" == *"must be a mapping"* ]] && ok "a list-shaped manifest is rejected without a traceback" || bad "list manifest" "rc=$rc $out"

case_missing_id() { # $1 = name, $2 = manifest, $3 = SKILL.md, $4 = missing ID
  local out rc
  out="$(run "$2" "$3")"; rc=$?
  if [[ $rc -ne 0 && "$out" == *"standard_prohibitions: missing ['$4']"* &&
        "$out" == *"SKILL.md declares"* && "$out" == *"manifest has"* ]]; then
    ok "$1 → red ($4)"
  else
    bad "$1 ($4)" "rc=$rc out=$out"
  fi
}

if [[ "$IDS" == *'"HP-7"'* ]]; then
  write_manifest "$SB/missing-hp-7.json" 'm["standard_prohibitions"].remove("HP-7")'
  case_missing_id "台帳から標準禁止事項を 1 件落とす" "$SB/missing-hp-7.json" "$SKILL" HP-7
else
  bad "SKILL.md の標準枠に HP-7 がある" "SKILL.md の標準枠に HP-7 が無い"
fi

write_manifest "$SB/none.json" 'm["lanes"][0]["worktree"]="none"; m["lanes"][0]["commit_allowed"]=False'
out="$(run "$SB/none.json")"; rc=$?
[[ $rc -eq 0 ]] && ok "worktree none + commit_allowed false is a valid commit-0 lane" || bad "commit-0 lane" "$out"

# SKILL.md の標準枠に HP-99 の行を 1 本足して検証する。
row='| HP-99 | 検査用の行 | 検査用 |'
awk -v row="$row" '/^\| HP-6 \|/ { print row } { print }' "$SKILL" >"$SB/SKILL-plus.md"
row_count="$(grep -Fxc -- "$row" "$SB/SKILL-plus.md")"
mutated_ids="$(skill_ids "$SB/SKILL-plus.md")"
expected_ids="$(python3 -c 'import json, sys; print(json.dumps(sorted(json.loads(sys.argv[1]) + ["HP-99"])))' "$IDS")"
if [[ "$row_count" == 1 && "$mutated_ids" == "$expected_ids" ]]; then
  case_missing_id "SKILL.md の標準枠に 1 行足す" "$SB/good.json" "$SB/SKILL-plus.md" HP-99
else
  bad "SKILL.md の標準枠に HP-99 の行を 1 本だけ足す" "行数=$row_count 期待する ID=$expected_ids 実測の ID=$mutated_ids"
fi

python3 -c 'import yaml' 2>/dev/null || echo "SKIP: PyYAML not installed; the YAML template check did not run"
python3 -c 'import yaml' 2>/dev/null && {
  out="$(python3 "$V" "$ROOT/skills/handover/lane-manifest.template.yaml" 2>&1)"
  [[ "$out" == *"standard_prohibitions: missing"* ]] && bad "template carries every HP id" "$out" || ok "the template carries every HP id in SKILL.md"
}

echo "---"
echo "pass=$pass fail=$fail"
[[ "$fail" -eq 0 ]]
