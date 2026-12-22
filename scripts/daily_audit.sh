#!/usr/bin/env bash
# Pre-run script for the daily-audit task. Runs the deterministic health checks and
# prints only what they find, so a healthy agent adds nothing to the prompt.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 "$here/context_file_check.py"
python3 "$here/cron_health_check.py"
if [ -x /opt/data/skills/shared/issue-ledger/ledger ]; then
  bash "$here/ledger_maintenance.sh"
fi
exit 0
