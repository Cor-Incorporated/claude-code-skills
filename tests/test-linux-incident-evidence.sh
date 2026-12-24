#!/usr/bin/env bash
# NEGATIVE-TEST-FOR: scripts/lib/linux_incident_evidence.py
# NEGATIVE-TEST-FOR: scripts/lib/linux_incident_flow.py
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
python3 -I -B "$root/tests/linux_incident_evidence_cases.py"
python3 -I -B "$root/tests/linux_incident_flow_cases.py"

# Run each existing refusal case against its own private copy of the recipe.
# An import error, broken fixture or unrelated assertion is not a detected mutation.
scratch="$(mktemp -d)"
trap 'rm -r "$scratch"' EXIT
mutate() {
  python3 -I -B - "$root" "$1" "$2" <<'PY'
import shutil
import sys
from pathlib import Path

root, driver, case = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
dest = driver.parent
for name in (
    "tests/linux_enrollment_cases.py", "tests/linux_recovery_fixture.py",
    "tests/linux_incident_evidence_cases.py", "tests/linux_incident_flow_cases.py",
    "scripts/lib/linux_enrollment.py", "scripts/lib/linux_enrollment_session.py",
    "scripts/lib/linux_enrollment_receiver.py", "scripts/lib/linux_incident_flow.py",
    "scripts/lib/linux_incident_evidence.py", "scripts/lib/secret_recipes.py",
    "scripts/lib/secret-verify-recipes.json", "scripts/lib/slack_oauth_code.py",
    "hooks/lib/aidd-ledger.sh",
):
    out = dest / name
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / name, out)

if case == "self-review":
    module = "evidence"
    guard = 'require(roles["owner"] != roles["approver"] and roles["operator"] != roles["examiner"])'
    mutant = 'require(roles["owner"] != roles["approver"])'
    probe = 'suite["exercise"](0, "self-review")'
elif case == "signature":
    module = "flow"
    guard = "require(proc.returncode == 0)"
    mutant = "require(proc.returncode is not None)"
    probe = """
key = Path(__file__).parent / "fixture"
suite["keygen"]("-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(key))
suite["exercise"](key, "signature")
"""
else:
    raise ValueError("unknown mutation")

source = dest / "scripts/lib" / f"linux_incident_{module}.py"
text = source.read_text()
if text.count(guard) != 1:
    raise ValueError("guard moved or ambiguous")
source.write_text(text.replace(guard, mutant))
driver.write_text(
    "import runpy\nfrom pathlib import Path\n"
    f'suite = runpy.run_path(str(Path(__file__).parent / "tests/linux_incident_{module}_cases.py"))\n'
    + probe + "\n"
)
PY
}
run_mutant() { python3 -I -B "$1"; }
for case_name in self-review signature; do
  driver="$scratch/$case_name/probe.py"
  mutate "$driver" "$case_name"
  if run_mutant "$driver" >"$scratch/out" 2>&1; then
    echo "FAIL: $case_name mutation escaped detection" >&2
    exit 1
  else
    rc=$?
    if [[ $rc != 1 ]] || ! grep -Fxq "AssertionError: $case_name" "$scratch/out"; then
      echo "FAIL: unexpected $case_name mutation result (exit $rc)" >&2
      exit 1
    fi
    echo "PASS: $case_name mutation detected by refusal case (exit 1)"
  fi
done
