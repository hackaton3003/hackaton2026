#!/usr/bin/env bash
# Load the mailnet egress allowlist at boot, before containerd starts any container (mailsentinel-firewall.service).
# The sets start empty: everything from mailnet except Ollama is dropped until run-once.sh refreshes the Google and
# DNS sets for a Gmail run. Without this, the table is gone after a reboot and run-once.sh refuses to run.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"
nft_apply_rules
nft_table_ok || die "allowlist did not load"
log "nftables allowlist loaded (table $NFT_TABLE)"
