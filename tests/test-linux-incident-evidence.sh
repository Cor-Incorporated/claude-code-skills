#!/usr/bin/env bash
# NEGATIVE-TEST-FOR: scripts/lib/linux_incident_evidence.py
# NEGATIVE-TEST-FOR: scripts/lib/linux_incident_flow.py
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
python3 -I -B "$root/tests/linux_incident_evidence_cases.py"
python3 -I -B "$root/tests/linux_incident_flow_cases.py"
