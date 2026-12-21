# Mail Sentinel host: shared constants and the mailnet egress allowlist (PRD ENV-4/5, §9; kata-nerdctl skill).
# Sourced by host/setup-host.sh and host/run-once.sh (both run as root). Not executable on its own.
# shellcheck shell=bash

DATA=${DATA:-/var/lib/mail-sentinel}
SVC_USER=mailsentinel
NET=mailnet
SUBNET=10.89.0.0/24
OLLAMA_IP=10.89.0.2
OLLAMA_PORT=11434
OLLAMA_IMAGE=docker.io/ollama/ollama
OLLAMA_LABEL=mailsentinel.ollama=mailnet-v1   # marks an Ollama container created by setup-host.sh on mailnet
VM_IMAGE=mailvm:latest
# The only Google endpoints the VM needs: token refresh and the Gmail API (google-api-python-client uses its
# bundled static discovery document, so www.googleapis.com is not needed).
GOOGLE_HOSTS=(oauth2.googleapis.com gmail.googleapis.com)
NFT_TABLE="inet mailsentinel"
# The run lock: run-once.sh holds it for a whole run, setup-host.sh waits for it. It lives in a root-only dir, never
# in the world-writable /run/lock, where any local user could pre-create and hold it and stop every run. The override
# exists for the tests; only root's environment (the unit, or sudo's reset env) can set it.
LOCK_DIR=/run/mail-sentinel
LOCK_FILE=${LOCK_FILE:-$LOCK_DIR/run.lock}
INSTALL_DIR=/usr/local/lib/mail-sentinel    # root-owned copy of host/ that the systemd units run

# Open the run lock on fd 9 (the caller then runs flock on fd 9). The default dir is created root-only and checked.
open_lock() {
  if [[ $LOCK_FILE == "$LOCK_DIR/run.lock" ]]; then
    [[ ! -L $LOCK_DIR ]] || die "$LOCK_DIR is a symlink"
    install -d -o root -g root -m 0700 "$LOCK_DIR"
    [[ -O $LOCK_DIR && ! -L $LOCK_DIR && $(stat -c '%a' "$LOCK_DIR") == 700 ]] || die "$LOCK_DIR is not root's 0700"
    # A lock file not created here (wrong owner or mode, e.g. by an older version with umask 022) may be held open
    # by another user: replace it. Ours (root, 0600) is never removed, so a running run keeps its lock.
    if [[ -e $LOCK_FILE || -L $LOCK_FILE ]] && ! [[ -f $LOCK_FILE && ! -L $LOCK_FILE && -O $LOCK_FILE &&
                                                   $(stat -c '%a' "$LOCK_FILE") == 600 ]]; then
      rm -f -- "$LOCK_FILE"
    fi
    (umask 077; : >>"$LOCK_FILE")
  else
    mkdir -p "$(dirname "$LOCK_FILE")"
  fi
  exec 9>>"$LOCK_FILE"
}

log() { printf '%s %s\n' "$(date -Is)" "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

# IPv4 addresses of one host name, one per line (the host's own resolver).
resolve4() { getent ahostsv4 "$1" | awk '{print $1}' | sort -u; }

# The host's real upstream DNS servers (IPv4), not the 127.0.0.53 stub. One per line; may be empty.
upstream_dns() {
  local f
  for f in /run/systemd/resolve/resolv.conf /etc/resolv.conf; do
    [[ -r $f ]] || continue
    awk '$1 == "nameserver" && $2 ~ /^[0-9.]+$/ && $2 !~ /^127\./ {print $2}' "$f"
  done | sort -u
}

# The egress allowlist for everything on mailnet (by source subnet, so it doesn't depend on the bridge's name):
#   - replies to allowed connections;
#   - Ollama (pinned IP) on 11434;
#   - DNS to the host's upstream resolvers only (set dns4);
#   - HTTPS to the resolved Google endpoints only (set google4);
#   - everything else from mailnet is dropped, including to the host itself, the LAN and the Ollama container's
#     own egress. Nothing outside may open a connection into mailnet.
# A drop in any base chain is final, so nerdctl/CNI's own accept rules can't undo it.
nft_ruleset() {
  cat <<EOF
table $NFT_TABLE {}
delete table $NFT_TABLE
table $NFT_TABLE {
  set google4 { type ipv4_addr; }
  set dns4 { type ipv4_addr; }
  set pull4 { type ipv4_addr; }

  chain forward {
    type filter hook forward priority filter - 10; policy accept;
    ip saddr $SUBNET ct state established,related accept
    ip saddr $SUBNET ip daddr $OLLAMA_IP tcp dport $OLLAMA_PORT accept
    ip saddr $SUBNET ip daddr @dns4 udp dport 53 accept
    ip saddr $SUBNET ip daddr @dns4 tcp dport 53 accept
    ip saddr $SUBNET ip daddr @google4 tcp dport 443 accept
    ip saddr @pull4 tcp dport 443 accept
    ip saddr $SUBNET counter drop
    ip daddr $SUBNET ct state established,related accept
    ip daddr $SUBNET counter drop
  }

  chain input {
    type filter hook input priority filter - 10; policy accept;
    ip saddr $SUBNET ct state established,related accept
    ip saddr $SUBNET counter drop
  }
}
EOF
}

# Load (or reload) the table. Idempotent; sets start empty, so call nft_refresh_sets afterwards.
nft_apply_rules() { nft_ruleset | nft -f -; }

# Empty the egress sets a run doesn't need: pull4 always (a killed --pull leaves Ollama's IP in it), and google4 +
# dns4 for a fixture run, which needs no network but Ollama.
nft_flush_sets() {
  local tx="flush set $NFT_TABLE pull4"$'\n' s
  for s in "$@"; do tx+="flush set $NFT_TABLE $s"$'\n'; done
  printf '%s' "$tx" | nft -f -
}

nft_table_present() { nft list table $NFT_TABLE >/dev/null 2>&1; }

# True only if the allowlist is really in force: both base chains exist and each ends mailnet traffic with its
# drop rule. run-once.sh starts no VM otherwise (fail closed): after a reboot or a `nft flush ruleset` the table
# is gone, and mailnet would have open egress.
nft_table_ok() {
  local chain listing drop
  drop="ip saddr ${SUBNET} counter packets [0-9]+ bytes [0-9]+ drop"
  for chain in forward input; do
    listing=$(nft list chain $NFT_TABLE "$chain" 2>/dev/null) || return 1
    grep -Eq "^[[:space:]]*${drop//./\\.}[[:space:]]*\$" <<<"$listing" || return 1
  done
}

# Refresh google4 and dns4 in one atomic transaction. Prints "--add-host=<name>:<ip>" lines on stdout so
# run-once.sh can pin each Google name to an address that is in the set (DNS round-robin can't pick another).
# Returns 1 without touching the sets if a Google name can't be resolved (offline: fixture mode still works).
nft_refresh_sets() {
  local h ip first tx="" pins=() n=0
  tx+="flush set $NFT_TABLE google4"$'\n'
  tx+="flush set $NFT_TABLE dns4"$'\n'
  for h in "${GOOGLE_HOSTS[@]}"; do
    first=""
    while read -r ip; do
      [[ -n $ip ]] || continue
      tx+="add element $NFT_TABLE google4 { $ip }"$'\n'
      [[ -n $first ]] || first=$ip
    done < <(resolve4 "$h")
    [[ -n $first ]] || { log "cannot resolve $h on the host"; return 1; }
    pins+=("--add-host=$h:$first")
  done
  while read -r ip; do
    [[ -n $ip ]] || continue
    tx+="add element $NFT_TABLE dns4 { $ip }"$'\n'
    n=$((n + 1))
  done < <(upstream_dns)
  [[ $n -gt 0 ]] || log "warning: no upstream DNS found; the VM relies on the pinned --add-host entries only"
  printf '%s' "$tx" | nft -f - || { log "nft set refresh failed"; return 1; }
  printf '%s\n' "${pins[@]}"
}
