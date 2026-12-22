#!/usr/bin/env bash
# Daily ledger housekeeping, run as a no-agent task. Prints nothing on success,
# so the task stays silent; any error output is delivered as the message.
set -euo pipefail
LEDGER=/opt/data/skills/shared/issue-ledger/ledger
[ -x "$LEDGER" ] || { echo "ledger-maintenance: $LEDGER is missing; add issue-ledger to access.skills"; exit 0; }
"$LEDGER" expire --days 14 --archive-days 30 --quiet
