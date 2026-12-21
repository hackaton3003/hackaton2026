#!/usr/bin/env bash
# Request one patrol run now (PRD SCHED-3/4, CONTRACT §3.1), as the operator (owner of $DATA/config) or with sudo.
# Writes $DATA/config/run-request.json atomically; mailvm-request.path then starts mailvm.service, which runs within
# about 5 s if no run is active and the 60 s cooldown has passed. If a request already waits, nothing is added, so
# any number of calls during a run gives exactly one extra run afterwards (SCHED-4).
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
exec python3 -I "$HERE/lib/patrol.py" request --data "${DATA:-/var/lib/mail-sentinel}"
