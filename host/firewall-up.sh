#!/usr/bin/env bash
# Load the mailnet egress allowlist at boot, before containerd starts any container (mailsentinel-firewall.service).
# The sets start empty: everything from mailnet except Ollama is dropped until run-once.sh refreshes the Google
# set for a Gmail run. The rules key on mailnet's bridge, read from nerdctl's CNI config (D111). Without this, the table is gone after a reboot and run-once.sh refuses to run.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"
if [[ ${1:-} == --check ]]; then   # containerd's ExecStartPre (systemd/containerd-mailsentinel.conf)
  nft_table_ok || die "mailnet allowlist missing: containerd not started (fail closed)"
  exit 0
fi
nft_apply_rules || die "could not load the allowlist (mailnet missing? run setup-host.sh)"
nft_table_ok || die "allowlist did not load"
log "nftables allowlist loaded (table $NFT_TABLE)"
