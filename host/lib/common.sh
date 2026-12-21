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
# nerdctl writes each network's CNI config here; the bridge name in it keys the allowlist (D111). Root's
# environment only (the unit, or sudo's reset env) can override it; the override exists for the tests.
CNI_NETCONF=${CNI_NETCONF:-/etc/cni/net.d}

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

# mailnet's Linux bridge, from nerdctl's CNI config (the "bridge" plugin's "bridge" field, e.g. nerdctl1).
# Fails if the network doesn't exist yet or the name looks wrong: the allowlist is never loaded without it.
mailnet_bridge() {
  local f="$CNI_NETCONF/nerdctl-$NET.conflist" br
  [[ -f $f && ! -L $f ]] || { log "no CNI config for $NET ($f): run setup-host.sh"; return 1; }
  br=$(python3 -I -c '
import json, sys
c = json.load(sys.stdin)
b = [p.get("bridge") for p in c.get("plugins", []) if isinstance(p, dict) and p.get("type") == "bridge"]
sys.exit(1) if len(b) != 1 or not isinstance(b[0], str) else print(b[0])' <"$f") || {
    log "no bridge name in $f"; return 1; }
  [[ $br =~ ^[A-Za-z0-9_.-]{1,15}$ ]] || { log "bad bridge name in $f"; return 1; }
  printf '%s' "$br"
}

# The egress allowlist for mailnet, keyed on its bridge ($1, D111): every packet that enters from the bridge is
# judged here, whatever its source address claims.
#   - IPv6, and IPv4 with a source outside $SUBNET (spoofed), are dropped first;
#   - replies to allowed connections;
#   - Ollama (pinned IP) on 11434;
#   - HTTPS to the resolved Google endpoints (set google4), for the VM only, never from Ollama's IP;
#   - during a model pull only (setup-host.sh): Ollama's IP (set pull4) gets HTTPS anywhere and DNS to the host's
#     upstream resolvers (set dns4). The VM gets no DNS at all: every name it uses is pinned with --add-host, so
#     DNS can't be a tunnel out;
#   - everything else from the bridge is dropped, including to the host itself, the LAN and Ollama's own egress.
#     Nothing outside may open a connection into mailnet (IPv4 or IPv6).
# The rules on the $SUBNET source stay as a second line, for mailnet addresses arriving on any other interface.
# A drop in any base chain is final, so nerdctl/CNI's own accept rules can't undo it.
nft_ruleset() {
  local br=$1
  cat <<EOF
table $NFT_TABLE {}
delete table $NFT_TABLE
table $NFT_TABLE {
  set google4 { type ipv4_addr; }
  set dns4 { type ipv4_addr; }
  set pull4 { type ipv4_addr; }

  chain forward {
    type filter hook forward priority filter - 10; policy accept;
    iifname "$br" meta nfproto ipv6 counter drop
    iifname "$br" ip saddr != $SUBNET counter drop
    iifname "$br" ct state established,related accept
    iifname "$br" ip daddr $OLLAMA_IP tcp dport $OLLAMA_PORT accept
    iifname "$br" ip saddr != $OLLAMA_IP ip daddr @google4 tcp dport 443 accept
    iifname "$br" ip saddr @pull4 ip daddr @dns4 udp dport 53 accept
    iifname "$br" ip saddr @pull4 ip daddr @dns4 tcp dport 53 accept
    iifname "$br" ip saddr @pull4 tcp dport 443 accept
    iifname "$br" counter drop
    ip saddr $SUBNET counter drop
    oifname "$br" ct state established,related accept
    oifname "$br" counter drop
    ip daddr $SUBNET ct state established,related accept
    ip daddr $SUBNET counter drop
  }

  chain input {
    type filter hook input priority filter - 10; policy accept;
    iifname "$br" ct state established,related accept
    iifname "$br" counter drop
    ip saddr $SUBNET ct state established,related accept
    ip saddr $SUBNET counter drop
  }
}
EOF
}

# Load (or reload) the table for mailnet's current bridge. Idempotent; sets start empty, so call nft_refresh_sets
# afterwards. If the bridge isn't known it still loads a fallback table that drops all mailnet traffic by address
# and all IPv6 on nerdctl's bridges ("br-*", "nerdctl*"; D114) (so an nftables restart never leaves a running
# Ollama with open egress), and returns 1: nft_table_ok fails on it, so no VM starts and containerd's --check
# fails (D113).
nft_apply_rules() {
  local br
  if ! br=$(mailnet_bridge); then
    nft_fallback_ruleset | nft -f - || log "could not load even the fallback table"
    return 1
  fi
  nft_ruleset "$br" | nft -f -
}

nft_fallback_ruleset() {
  cat <<EOF
table $NFT_TABLE {}
delete table $NFT_TABLE
table $NFT_TABLE {
  chain forward {
    type filter hook forward priority filter - 10; policy accept;
    meta nfproto ipv4 ip saddr $SUBNET counter drop
    meta nfproto ipv4 ip daddr $SUBNET counter drop
    iifname "br-*" meta nfproto ipv6 counter drop
    oifname "br-*" meta nfproto ipv6 counter drop
    iifname "nerdctl*" meta nfproto ipv6 counter drop
    oifname "nerdctl*" meta nfproto ipv6 counter drop
  }

  chain input {
    type filter hook input priority filter - 10; policy accept;
    ip saddr $SUBNET ct state established,related accept
    ip saddr $SUBNET counter drop
    iifname "br-*" meta nfproto ipv6 ct state != established,related counter drop
    iifname "nerdctl*" meta nfproto ipv6 ct state != established,related counter drop
  }
}
EOF
}

# Empty the egress sets a run doesn't need: pull4 + dns4 always (a killed --pull leaves Ollama's IP in them), and
# the sets named (google4 for a fixture run, which needs no network but Ollama, and after every run).
nft_flush_sets() {
  local tx="flush set $NFT_TABLE pull4"$'\n'"flush set $NFT_TABLE dns4"$'\n' s
  for s in "$@"; do tx+="flush set $NFT_TABLE $s"$'\n'; done
  printf '%s' "$tx" | nft -f -
}

nft_table_present() { nft list table $NFT_TABLE >/dev/null 2>&1; }

# True only if the allowlist is really in force for mailnet's current bridge: both base chains exist and each has
# its bridge drop and its $SUBNET drop, and forward drops IPv6 and spoofed sources from the bridge. run-once.sh
# starts no VM otherwise (fail closed): after a reboot or a `nft flush ruleset` the table is gone, and a table
# loaded for an earlier bridge (mailnet re-created) would not filter the new one.
nft_table_ok() {
  local chain listing br c='counter packets [0-9]+ bytes [0-9]+' line
  br=$(mailnet_bridge) || return 1
  br=${br//./\\.}
  local -a need_all=("iifname \"$br\" $c drop" "ip saddr ${SUBNET//./\\.} $c drop")
  local -a need_fwd=("iifname \"$br\" meta nfproto ipv6 $c drop"
                     "iifname \"$br\" ip saddr != ${SUBNET//./\\.} $c drop"
                     "oifname \"$br\" $c drop")
  for chain in forward input; do
    listing=$(nft list chain $NFT_TABLE "$chain" 2>/dev/null) || return 1
    for line in "${need_all[@]}"; do grep -Eq "^[[:space:]]*${line}[[:space:]]*\$" <<<"$listing" || return 1; done
    [[ $chain == forward ]] || continue
    for line in "${need_fwd[@]}"; do grep -Eq "^[[:space:]]*${line}[[:space:]]*\$" <<<"$listing" || return 1; done
  done
}

# Refresh google4 in one atomic transaction (the VM gets no DNS, D111). Prints "--add-host=<name>:<ip>" lines on stdout so
# run-once.sh can pin each Google name to an address that is in the set (DNS round-robin can't pick another).
# Returns 1 without touching the sets if a Google name can't be resolved (offline: fixture mode still works).
nft_refresh_sets() {
  local h ip first tx="" pins=()
  tx+="flush set $NFT_TABLE google4"$'\n'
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
  printf '%s' "$tx" | nft -f - || { log "nft set refresh failed"; return 1; }
  printf '%s\n' "${pins[@]}"
}

# Open egress for an Ollama model pull (setup-host.sh --pull, under the run lock): HTTPS anywhere and DNS to the
# host's upstream resolvers, for Ollama's IP only, in one transaction. nft_flush_sets closes both again.
nft_open_pull() {
  local ip n=0 tx="add element $NFT_TABLE pull4 { $OLLAMA_IP }"$'\n'
  while read -r ip; do
    [[ -n $ip ]] || continue
    tx+="add element $NFT_TABLE dns4 { $ip }"$'\n'
    n=$((n + 1))
  done < <(upstream_dns)
  [[ $n -gt 0 ]] || { log "no upstream DNS server found on the host: Ollama can't resolve the registry"; return 1; }
  printf '%s' "$tx" | nft -f -
}
