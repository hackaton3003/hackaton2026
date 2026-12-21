#!/usr/bin/env bash
# Mail Sentinel host setup (PRD ENV-4/5, IN-3, §9; CONTRACT §2; kata-nerdctl skill). Idempotent: safe to re-run.
# Runs after host/bootstrap-demo.sh (which installs containerd, nerdctl, Kata, the NVIDIA toolkit and Ollama).
#
#   sudo host/setup-host.sh                 service user, $DATA perms, mailnet + allowlist, Ollama on mailnet, VM image
#   sudo host/setup-host.sh --pull MODEL    also pull MODEL into Ollama (egress opened for Ollama only, then closed)
#   sudo host/setup-host.sh --no-build      skip building the mailvm image
#   sudo host/setup-host.sh --fixtures DIR  copy DIR/eml/*.eml to $DATA/fixtures (MAIL_SOURCE=fixtures backup, IN-8)
#   sudo host/setup-host.sh --enable        also start the patrol (mailvm.timer + mailvm-request.path)
#
# Env: OPERATOR=<login>  (default: $SUDO_USER) the desktop operator, who owns config/, app/ and vault/.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"

PULL=""; BUILD=1; FIXTURES=""; ENABLE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --pull) PULL=${2:?--pull needs a model name}; shift 2 ;;
    --no-build) BUILD=0; shift ;;
    --fixtures) FIXTURES=${2:?--fixtures needs a dir with eml/}; shift 2 ;;
    --enable) ENABLE=1; shift ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) die "unknown option $1" ;;
  esac
done

[[ $EUID -eq 0 ]] || die "run with sudo (nerdctl, nft and chown need root)"
OPERATOR=${OPERATOR:-${SUDO_USER:-}}
[[ -n $OPERATOR && $OPERATOR != root ]] || die "set OPERATOR=<desktop login> (the app never runs as root)"
id "$OPERATOR" >/dev/null 2>&1 || die "no such user: $OPERATOR"
command -v nerdctl >/dev/null || die "nerdctl missing: run host/bootstrap-demo.sh first"
command -v nft >/dev/null || die "nft missing: apt-get install nftables"

# --- 1. service user ---------------------------------------------------------------------------------------
if ! id "$SVC_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$SVC_USER"
  log "created service user $SVC_USER"
fi
id -nG "$OPERATOR" | tr ' ' '\n' | grep -qx "$SVC_USER" || {
  usermod -aG "$SVC_USER" "$OPERATOR"
  log "added $OPERATOR to group $SVC_USER (log out and back in)"
}

# --- 2. $DATA tree (ENV-4) ---------------------------------------------------------------------------------
# The service user owns $DATA, state/, runs/ and secrets/. The operator (in group mailsentinel) can read runs/
# and owns the app's own dirs: config/ (setgid, so the VM's service user can read what the app writes), app/,
# vault/. Nothing is world-readable: mail content stays between the two accounts.
mkd() { install -d -o "$1" -g "$SVC_USER" -m "$2" "$3"; chown "$1:$SVC_USER" "$3"; chmod "$2" "$3"; }
mkd "$SVC_USER" 0750 "$DATA"
mkd "$SVC_USER" 0750 "$DATA/state"
mkd "$SVC_USER" 0750 "$DATA/runs"
mkd "$SVC_USER" 0700 "$DATA/secrets"
mkd "$OPERATOR" 2750 "$DATA/config"
mkd "$OPERATOR" 0750 "$DATA/app"
mkd "$OPERATOR" 0750 "$DATA/vault"
# Secrets: service user only, 0600 (names and contents are never printed).
find "$DATA/secrets" -maxdepth 1 -type f -exec chown "$SVC_USER:$SVC_USER" {} + -exec chmod 0600 {} +
# Config files the app already wrote: readable by the VM's service user through the group, never writable by it.
find "$DATA/config" -maxdepth 1 -type f -exec chgrp "$SVC_USER" {} + -exec chmod g+r,g-w,o-rwx {} +
find "$DATA/state" -maxdepth 1 -type f -exec chown "$SVC_USER:$SVC_USER" {} + -exec chmod 0640 {} +
log "\$DATA tree ok ($DATA)"

# --- 3. mailnet + egress allowlist (ENV-5, §9) -------------------------------------------------------------
if nerdctl network inspect "$NET" >/dev/null 2>&1; then
  nerdctl network inspect "$NET" | grep -q "\"$SUBNET\"" \
    || die "network $NET exists with another subnet; remove it (nerdctl network rm $NET) and re-run"
else
  nerdctl network create --subnet "$SUBNET" "$NET" >/dev/null
  log "created network $NET ($SUBNET)"
fi
# Wait for an active run (run-once.sh holds the lock), so the reload never empties the sets under a running VM.
open_lock
flock -w 600 9 || die "a run still holds $LOCK_FILE after 10 min"
nft_apply_rules || die "could not load the nft allowlist for $NET"
nft_refresh_sets >/dev/null || log "warning: Google allowlist empty (offline?); run-once.sh refreshes it every run"
log "nftables allowlist loaded (table $NFT_TABLE)"

# --- 4. Ollama on mailnet (volume 'ollama' keeps the pulled models) -----------------------------------------
ollama_ok() {
  [[ $(nerdctl inspect -f '{{.State.Running}}' ollama 2>/dev/null) == true ]] &&
  [[ $(nerdctl inspect -f "{{index .Config.Labels \"${OLLAMA_LABEL%%=*}\"}}" ollama 2>/dev/null) == "${OLLAMA_LABEL#*=}" ]]
}
# A pull resolves through the --dns servers fixed when the container was made, and dns4 opens only the host's
# current ones: after a network change (another venue's DHCP) they differ, so recreate Ollama first (D113).
ollama_dns_ok() {
  [[ -z $PULL ]] && return 0
  [[ $(nerdctl exec ollama awk '$1 == "nameserver" {print $2}' /etc/resolv.conf 2>/dev/null | sort -u) \
     == "$(upstream_dns)" ]]
}
dns_args=()
while read -r ip; do [[ -n $ip ]] && dns_args+=(--dns "$ip"); done < <(upstream_dns)
if ollama_ok && ollama_dns_ok; then
  log "ollama already on $NET"
else
  nerdctl rm -f ollama >/dev/null 2>&1 || true
  common=(-d --name ollama --restart always --network "$NET" --ip "$OLLAMA_IP" --label "$OLLAMA_LABEL"
          "${dns_args[@]}" -v ollama:/root/.ollama)
  if ! nerdctl run "${common[@]}" --gpus all "$OLLAMA_IMAGE" >/dev/null; then
    nerdctl rm -f ollama >/dev/null 2>&1 || true
    nerdctl run "${common[@]}" --device nvidia.com/gpu=all "$OLLAMA_IMAGE" >/dev/null
  fi
  log "ollama recreated on $NET at $OLLAMA_IP"
fi
for _ in $(seq 30); do nerdctl exec ollama ollama list >/dev/null 2>&1 && break; sleep 2; done
nerdctl exec ollama ollama list >/dev/null 2>&1 || die "ollama not answering: nerdctl logs ollama"

if [[ -n $PULL ]]; then
  # Ollama has no egress. Open HTTPS and DNS for its IP only while pulling, and close them again whatever happens.
  close_pull() { nft_flush_sets || true; }
  trap close_pull EXIT
  nft_open_pull || die "could not open the pull sets"
  nerdctl exec ollama ollama pull "$PULL"
  close_pull
  trap - EXIT
  log "pulled $PULL"
fi

# --- 5. VM image -------------------------------------------------------------------------------------------
if [[ $BUILD == 1 ]]; then
  nerdctl build -q -t "$VM_IMAGE" -f "$REPO/vm/Containerfile" "$REPO/vm" >/dev/null
  log "built $VM_IMAGE"
fi

# --- 6. fixtures for the offline backup (IN-8) ---------------------------------------------------------------
if [[ -n $FIXTURES ]]; then
  [[ -d $FIXTURES/eml ]] || die "--fixtures: $FIXTURES/eml not found"
  mkd "$SVC_USER" 0750 "$DATA/fixtures"
  mkd "$SVC_USER" 0750 "$DATA/fixtures/eml"
  find "$DATA/fixtures/eml" -mindepth 1 -maxdepth 1 -delete
  # Each file is read with the operator's rights (runuser cat), never root's: a name swapped for a symlink to a
  # root-only file between the listing and the copy yields nothing the operator couldn't read anyway.
  while IFS= read -r -d '' f; do
    base=${f##*/}
    [[ $base =~ ^[A-Za-z0-9_-]{1,64}\.eml$ ]] || { log "skipped a fixture whose stem isn't a mail id (D54)"; continue; }
    dest="$DATA/fixtures/eml/$base"
    runuser -u "$OPERATOR" -- head -c 26214400 -- "$f" > "$dest.tmp"   # 25 MB cap per mail
    chown "$SVC_USER:$SVC_USER" "$dest.tmp"; chmod 0640 "$dest.tmp"; mv -f "$dest.tmp" "$dest"
  done < <(find "$FIXTURES/eml" -maxdepth 1 -type f -name '*.eml' -print0)
  log "fixtures copied to $DATA/fixtures ($(find "$DATA/fixtures/eml" -type f | wc -l) mails)"
fi

# --- 7. host scripts + systemd units (SCHED, CONTRACT §3.1) -------------------------------------------------
# The units run a root-owned copy in $INSTALL_DIR, never the repo: root must not execute files the operator can edit.
install -d -o root -g root -m 0755 "$INSTALL_DIR" "$INSTALL_DIR/lib"
install -o root -g root -m 0755 -t "$INSTALL_DIR" "$HERE/run-once.sh" "$HERE/run-now.sh" "$HERE/firewall-up.sh"
install -o root -g root -m 0644 -t "$INSTALL_DIR/lib" "$HERE/lib/common.sh" "$HERE/lib/patrol.py"
for unit in mailvm.service mailvm.timer mailvm-request.path mailsentinel-firewall.service; do
  sed -e "s|@INSTALL_DIR@|$INSTALL_DIR|g" -e "s|@DATA@|$DATA|g" "$HERE/systemd/$unit" > "/etc/systemd/system/$unit.tmp"
  chmod 0644 "/etc/systemd/system/$unit.tmp"
  mv -f "/etc/systemd/system/$unit.tmp" "/etc/systemd/system/$unit"
done
install -d -o root -g root -m 0755 /etc/systemd/system/containerd.service.d
sed "s|@INSTALL_DIR@|$INSTALL_DIR|g" "$HERE/systemd/containerd-mailsentinel.conf" \
  > /etc/systemd/system/containerd.service.d/mailsentinel.conf
chmod 0644 /etc/systemd/system/containerd.service.d/mailsentinel.conf
systemctl daemon-reload
systemctl enable mailsentinel-firewall.service >/dev/null 2>&1
systemctl start mailsentinel-firewall.service   # reloads the table (empty sets); run-once.sh refreshes them per run
log "installed $INSTALL_DIR and the systemd units; firewall unit enabled for boot"
if [[ $ENABLE == 1 ]]; then
  systemctl enable --now mailvm.timer mailvm-request.path >/dev/null 2>&1
  log "patrol enabled (mailvm.timer, mailvm-request.path)"
else
  log "patrol not enabled; start it with: sudo systemctl enable --now mailvm.timer mailvm-request.path"
fi

log "setup-host done. Next: sudo $INSTALL_DIR/run-once.sh (MAIL_SOURCE=fixtures for the offline backup)."
