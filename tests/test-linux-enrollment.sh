#!/usr/bin/env bash
# NEGATIVE-TEST-FOR: scripts/lib/linux_enrollment.py
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
python3 -I -B "$root/tests/linux_enrollment_cases.py"

# Only mutate the isolated copy. The in-process fixture replaces all provider I/O.
scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
python3 -I -B - "$root" "$scratch" <<'PY'
import shutil,sys
from pathlib import Path
root,dest=map(Path,sys.argv[1:])
for name in ("scripts/lib/linux_enrollment.py","scripts/lib/secret_recipes.py",
             "scripts/lib/secret-verify-recipes.json","scripts/lib/slack_oauth_code.py",
             "tests/linux_enrollment_cases.py","hooks/lib/aidd-ledger.sh"):
    out=dest/name
    out.parent.mkdir(exist_ok=True,parents=True)
    shutil.copyfile(root/name, out)
impl=dest/"scripts/lib/linux_enrollment.py"
s=impl.read_text()
guard='require(who["email"].casefold() == self.t["operator"] and [x["id"] for x in who["accounts"]] == [self.t["account"]])'
import re
match=re.search(r'require\(\s*who\["email"\].*?self\.t\["account"\]\]\s*\)',s,re.S)
assert match and ''.join(match[0].split())==''.join(guard.split())
impl.write_text(s[:match.start()]+'require(True)'+s[match.end():])
case=dest/"tests/linux_enrollment_cases.py"
case.write_text(case.read_text().split('if __name__ == "__main__":')[0]+'exercise("node1", "account")\n')
PY
if python3 -I -B "$scratch/tests/linux_enrollment_cases.py" >"$scratch/out" 2>&1; then
  echo "FAIL account guard removal not detected" >&2
  exit 1
else
  rc=$?
  [[ $rc == 1 ]]
  grep -q '^AssertionError: account$' "$scratch/out"
  echo 'PASS mutation: missing company check rejected by the account case, exit 1'
fi
