#!/usr/bin/env bash
# skills/handover/validate-lane-manifest.py の検査。
#
# 起点 (2026-10-29): 7 本の依頼に「レーン → repo パス」が無く、3 レーンが編集 0 で停止。
# 台帳が「撃てる」ことを、実際の git repo と bare origin で確かめる。
#
# 台帳や文言の写しを 1 点だけ変え、該当する理由で red になるか確かめる。
# 標準禁止事項の ID と HP-7 の文言は、宣言の間で一致するか確かめる。
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
V="$ROOT/skills/handover/validate-lane-manifest.py"
SKILL="$ROOT/skills/handover/SKILL.md"
CLAUSES="$ROOT/skills/handover/common-clauses.md"
TEMPLATE="$ROOT/skills/handover/lane-manifest.template.yaml"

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

ids = re.findall(r"^\|\s*(HP-\d+)\s*\|", Path(sys.argv[1]).read_text(encoding="utf-8"), re.M)
print(json.dumps(sorted(set(ids))))
PY
}
IDS="$(skill_ids "$SKILL")" || exit 1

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
with open(out, "w", encoding="utf-8") as manifest:
    json.dump(m, manifest)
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

check_template_ids() {
  python3 - "$1" "$IDS" <<'PY'
import json, sys
from pathlib import Path

import yaml

template = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
declared = set(json.loads(sys.argv[2]))
listed = set(template["standard_prohibitions"])
if declared != listed:
    sys.exit(
        f"standard_prohibitions: missing {sorted(declared - listed)}, extra {sorted(listed - declared)}"
        f" (SKILL.md declares {sorted(declared)}, template has {sorted(listed)})"
    )
PY
}

if python3 -c 'import yaml' 2>/dev/null; then
  if out="$(check_template_ids "$TEMPLATE" 2>&1)"; then
    ok "台帳ひな形と SKILL.md の標準禁止事項 ID が一致する"
  else
    bad "台帳ひな形と SKILL.md の標準禁止事項 ID が一致する" "$out"
  fi

  if [[ "$fail" -eq 0 ]]; then
    expected_lists="$(python3 - "$TEMPLATE" "$SB/template-missing-hp-7.yaml" "$IDS" <<'PY'
import json, sys
from pathlib import Path

import yaml

template = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
template["standard_prohibitions"].remove("HP-7")
Path(sys.argv[2]).write_text(yaml.safe_dump(template), encoding="utf-8")
declared = set(json.loads(sys.argv[3]))
print(f"SKILL.md declares {sorted(declared)}, template has {sorted(declared - {'HP-7'})}")
PY
)" || exit 1
    out="$(check_template_ids "$SB/template-missing-hp-7.yaml" 2>&1)"; rc=$?
    if [[ "$rc" -eq 1 && "$out" == *"standard_prohibitions: missing ['HP-7'], extra []"* &&
          "$out" == *"$expected_lists"* ]]; then
      ok "台帳ひな形から HP-7 を落とすと欠落と両方の一覧を報告する"
    else
      bad "台帳ひな形から HP-7 を落とす" "rc=$rc out=$out"
    fi
  else
    echo "SKIP: 先行の検査が失敗したため、台帳ひな形の HP-7 削除を検査しない"
  fi
else
  echo "SKIP: PyYAML が無いため、台帳ひな形の ID を検査しない"
fi

check_hp7_wording() {
  python3 - "$1" "$CLAUSES" <<'PY'
import re, sys
from pathlib import Path

skill = Path(sys.argv[1]).read_text(encoding="utf-8")
clauses = Path(sys.argv[2]).read_text(encoding="utf-8")
rows = re.findall(r"^\|[ \t]*HP-7[ \t]*\|([^|\n]*)\|", skill, re.M)
if len(rows) != 1 or not rows[0].strip():
    sys.exit("HP-7 の文言のある表の行が 1 行必要")
bullets = re.findall(r"^- (\*\*操作全体を見て、秘密を取る command .*?)[ \t]*\(HP-7\)[ \t]*$", clauses, re.M)
if len(bullets) != 1:
    sys.exit("HP-7 の条項が 1 行必要")
if rows[0].strip() not in bullets[0].replace("**", ""):
    sys.exit("HP-7 の表の文言が条項の文言と一致しない")
PY
}

if out="$(check_hp7_wording "$SKILL" 2>&1)"; then
  ok "HP-7 の表と条項の文言が一致する"
else
  bad "HP-7 の表と条項の文言が一致する" "$out"
fi

if [[ "$fail" -eq 0 ]]; then
  python3 - "$SKILL" "$SB/SKILL-hp7-wording.md" <<'PY' || exit 1
import re, sys
from pathlib import Path

skill = Path(sys.argv[1]).read_text(encoding="utf-8")
mutated, count = re.subn(r"^(\|[ \t]*HP-7[ \t]*\|[ \t]*)[^|\s]", r"\g<1>仮", skill, flags=re.M)
if count != 1 or mutated == skill:
    sys.exit("HP-7 の文言を 1 文字変更できなかった")
Path(sys.argv[2]).write_text(mutated, encoding="utf-8")
PY
  out="$(check_hp7_wording "$SB/SKILL-hp7-wording.md" 2>&1)"; rc=$?
  if [[ "$rc" -eq 1 && "$out" == "HP-7 の表の文言が条項の文言と一致しない" ]]; then
    ok "HP-7 の表の文言を 1 文字変えると不一致を報告する"
  else
    bad "HP-7 の表の文言を 1 文字変える" "rc=$rc out=$out"
  fi
else
  echo "SKIP: 先行の検査が失敗したため、HP-7 の表の文言変更を検査しない"
fi

echo "---"
echo "pass=$pass fail=$fail"
[[ "$fail" -eq 0 ]]
