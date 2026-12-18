#!/usr/bin/env bash
# NEGATIVE-TEST-FOR: scripts/lib/tunnel_vault.py
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
python3 -I -B "$ROOT/tests/tunnel_vault_cases.py"

# The same fake provider must expose a removed tunnel check (pair18).
SB="$(mktemp -d)"
trap 'rm -rf "$SB"' EXIT
MUTANT="$SB/tests/tunnel_vault_cases.py"
python3 - "$ROOT" "$MUTANT" <<'PY'
from pathlib import Path
import sys
root, driver = map(Path, sys.argv[1:])
impl = Path("scripts/lib/tunnel_vault.py")
source = (root / impl).read_text()
guard = 'token["t"] == t["tunnel"]'
assert source.count(guard) == 1
dest = driver.parents[1] / impl
dest.parent.mkdir(parents=True)
dest.write_text(source.replace(guard, "True"))
driver.parent.mkdir()
driver.write_text((root / "tests" / driver.name).read_text().split("with tempfile.TemporaryDirectory() as tmp:")[0]
                  + 'with tempfile.TemporaryDirectory() as tmp:\n    exercise(Path(tmp), "bad_tunnel")\n')
PY
run_mutant() { python3 -I -B "$1"; }
if run_mutant "$MUTANT" >"$SB/mutation.log" 2>&1; then
  echo 'FAIL: mismatched Tunnel accepted without detection' >&2
  exit 1
else
  rc=$?
  [[ "$rc" == 1 ]]
  grep -q '^AssertionError: wrong tunnel reached create$' "$SB/mutation.log"
  echo 'PASS mutation: removing the Tunnel ID check makes the negative case fail with exit 1'
fi
