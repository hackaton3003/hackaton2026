#!/usr/bin/env bash
# Mail Sentinel: one patrol decision and, if due, one run in a fresh Kata VM (PRD IN-3, §12.6 SCHED; CONTRACT §2,
# §3.1; kata-nerdctl skill). Started every minute by mailvm.timer and on each "run now" by mailvm-request.path,
# both through mailvm.service (root: nerdctl, nft). Every start decides before any VM exists:
#   1. flock -n: if a run holds the lock, exit 0 (its own end-of-run check leaves a waiting request for the next tick)
#   2. host/lib/patrol.py decide: not due, or within 60 s of the last run's end -> exit 0, no VM
#   3. fail closed: the mailnet nft allowlist must be loaded, or no VM starts (exit 1)
#   3b. reachability check (SCHED-7, CONTRACT §3.1 4b), ≤ 10 s, as the service user, no token, no mail: Gmail and
#      OAuth answer (Gmail mode), Ollama answers with the model. On a failure: no VM, last_check + last_attempt_at
#      in scheduler.json (the waiting request is used up), exit 0
#   4. commit scheduler.json (running, last_started_at, next_run_at), run the VM under timeout 540,
#      promote state.json after DONE, and always write running: false + last_finished_at at the end.
#
# Env: MAIL_SOURCE  unset (Gmail) | gmail | fixtures. Passed to the VM exactly as given, or not at all; any other
#                   value makes the VM write an INTERNAL error run (IN-8). Set it in /etc/default/mail-sentinel.
#      DATA         default /var/lib/mail-sentinel.   TZ  operator zone for the VM (default: the host's zone).
set -euo pipefail
umask 027

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"
patrol() { local cmd=$1; shift; python3 -I "$HERE/lib/patrol.py" "$cmd" --data "$DATA" "$@"; }

# --- 1. lock (IN-3: runs never overlap) -------------------------------------------------------------------
open_lock
if ! flock -n 9; then
  log "a run is active (lock held): nothing to do"
  exit 0
fi

# --- 2. decide (SCHED, CONTRACT §3.1 steps 2-4) -----------------------------------------------------------
rc=0
plan=$(patrol decide) || rc=$?
if [[ $rc -eq 10 ]]; then
  log "no run: $plan"
  exit 0
elif [[ $rc -ne 0 ]]; then
  die "scheduler decision failed (rc $rc)"
fi

# --- 3. preflight, still before any VM: fail closed ---------------------------------------------------------
nft_table_ok || die "nft allowlist '$NFT_TABLE' is missing or incomplete: no VM without it (fail closed). \
Run: sudo systemctl restart mailsentinel-firewall.service (or sudo host/setup-host.sh)"
svc_uid=$(id -u "$SVC_USER") && svc_gid=$(id -g "$SVC_USER") || die "service user $SVC_USER missing: run setup-host.sh"

source_mode=gmail
if [[ ${MAIL_SOURCE+set} == set ]]; then
  case "$MAIL_SOURCE" in
    gmail) ;;
    fixtures) source_mode=fixtures ;;
    *) source_mode=invalid ;;   # still passed through: the VM records an INTERNAL error run (IN-8)
  esac
fi
# --- 3b. reachability check (SCHED-7), still before any VM ----------------------------------------------------
# All curls run in parallel (Google 4 s each, Ollama 3 s): the whole check takes at most ~4 s. Any HTTP answer
# from Google counts as reachable; curl exit 6 = DNS, anything else = unreachable. curl -q (first argument) skips
# the service user's ~/.curlrc ($DATA), --proto pins the scheme, and the run lock (fd 9) is closed for the check (D110).
as_svc() { if [[ $EUID -eq 0 ]]; then runuser -u "$SVC_USER" -- "$@"; else "$@"; fi; }
reach_check() {   # $1: an empty root-only temp dir. Prints the failure code, or nothing
  local tmp=$1 h rc code=""
  if [[ $source_mode == gmail ]]; then
    for h in oauth2.googleapis.com gmail.googleapis.com; do
      ( rc=0; as_svc curl -q -sS --proto =https -o /dev/null --max-time 4 "https://$h/" 2>/dev/null || rc=$?; echo "$rc" >"$tmp/$h" ) &
    done
  fi
  ( rc=0; as_svc curl -q -sS --proto =http --max-time 3 --max-filesize 4194304 "http://$OLLAMA_IP:$OLLAMA_PORT/api/tags" \
      >"$tmp/tags" 2>/dev/null || rc=$?; echo "$rc" >"$tmp/ollama" ) &
  wait
  if [[ $source_mode == gmail ]]; then
    for h in oauth2.googleapis.com gmail.googleapis.com; do
      rc=$(<"$tmp/$h")
      if [[ $rc == 6 ]]; then code=NET_DNS; break
      elif [[ $rc != 0 ]]; then code=GMAIL_UNREACHABLE; fi
    done
  fi
  if [[ -z $code ]]; then
    if [[ $(<"$tmp/ollama") != 0 ]]; then code=OLLAMA_DOWN
    elif ! patrol model-ok <"$tmp/tags"; then code=MODEL_MISSING; fi
  fi
  printf '%s' "$code"
}
check_tmp=$(mktemp -d) && [[ -d $check_tmp ]] || die "could not create a temp dir for the reachability check"
check=$(reach_check "$check_tmp" 9>&-)
rm -rf -- "$check_tmp"
if [[ -n $check ]]; then
  patrol check-failed --code "$check" <<<"$plan" || die "could not write scheduler.json"
  log "no run: reachability check failed ($check); no VM started (SCHED-7)"
  exit 0
fi

mounts=(-v "$DATA/config:/config:ro" -v "$DATA/state:/state:ro")
pins=()
if [[ $source_mode == fixtures ]]; then
  [[ -d $DATA/fixtures/eml && ! -L $DATA/fixtures ]] \
    || die "MAIL_SOURCE=fixtures but $DATA/fixtures/eml is missing: sudo host/setup-host.sh --fixtures DIR"
  mounts+=(-v "$DATA/fixtures:/fixtures:ro")
fi
if [[ $source_mode != gmail ]]; then
  # No Gmail: the VM needs no egress but Ollama, so the Google set of an earlier Gmail run is emptied.
  nft_flush_sets google4 || die "could not empty the egress sets (fail closed)"
else
  nft_flush_sets || die "could not empty pull4 (fail closed)"
  # The token is mounted read-only, only in Gmail mode, and only if it's a regular file with one link, owned by
  # the service user with mode 0600, in its 0700 secrets dir (no symlinks; D116 L2, D117). Otherwise it isn't
  # mounted: the VM still runs and records GMAIL_REAUTH, so the operator sees it in the app.
  token_dir="$DATA/secrets"
  token="$token_dir/gmail-token.json"
  if [[ ! -e $token && ! -L $token ]]; then
    log "warning: no Gmail token (run sudo host/gmail-auth.py); the run will record the error"
  elif [[ -L $token_dir || ! -d $token_dir || $(stat -c '%u %a' -- "$token_dir") != "$svc_uid 700" ]]; then
    log "refusing the Gmail token: $token_dir must be a real dir owned by $SVC_USER, mode 0700 (setup-host.sh)"
  elif [[ -L $token || ! -f $token || $(stat -c '%u %a %h' -- "$token") != "$svc_uid 600 1" ]]; then
    log "refusing the Gmail token: it must be a regular file owned by $SVC_USER, mode 0600 (sudo host/gmail-auth.py)"
  else
    mounts+=(-v "$token:/secrets/gmail-token.json:ro")
  fi
  # Refresh the Google allowlist set and pin each Google name to an address that is in the set (no DNS, D111).
  if pin_lines=$(nft_refresh_sets); then
    while read -r line; do [[ -n $line ]] && pins+=("$line"); done <<<"$pin_lines"
  else
    nft_flush_sets google4 || die "could not empty the egress sets (fail closed)"
    log "warning: allowlist refresh failed (offline?); the run will record the error"
  fi
fi

run_id=$(date -u +%Y%m%dT%H%M%SZ)   # CONTRACT §2
env_args=(-e "RUN_ID=$run_id" -e "OLLAMA_URL=http://ollama:$OLLAMA_PORT")
[[ ${MAIL_SOURCE+set} == set ]] && env_args+=(-e "MAIL_SOURCE=$MAIL_SOURCE")
vm_tz=${TZ:-$(timedatectl show -p Timezone --value 2>/dev/null || true)}
[[ -n $vm_tz ]] && env_args+=(-e "TZ=$vm_tz")

out="$DATA/runs/$run_id"
name="mailvm-$run_id"

# --- 4. commit the start, then run --------------------------------------------------------------------------
reason=$(python3 -I -c 'import json,sys; print(json.load(sys.stdin)["reason"])' <<<"$plan")
patrol commit <<<"$plan" || die "could not write scheduler.json"
end_run() {
  local rc=$?
  trap - EXIT
  nerdctl rm -f "$name" >/dev/null 2>&1 || true
  # Between runs mailnet needs nothing but Ollama: no Google, no pull.
  nft_flush_sets google4 || log "warning: could not empty the egress sets after the run"
  patrol finish || log "warning: could not write running: false to scheduler.json"
  exit "$rc"
}
trap end_run EXIT
trap 'exit 143' TERM INT
log "run $run_id starts ($reason; source $source_mode)"

# A fresh dir, never an earlier run's (a clock moved back could repeat a run_id; the VM would wipe that run).
mkdir -m 0750 "$out" || die "run dir $out already exists"
chown "$SVC_USER:$SVC_USER" "$out"
# The VM's output goes to the journal, capped at 64 KiB; the rest is drained so nerdctl never gets SIGPIPE.
cap_output() { { head -c 65536; cat >/dev/null; } >&2; }
# fd 9 (the lock) is closed for nerdctl so no leftover process can keep holding it. -k: SIGKILL 20 s after TERM.
set +e
timeout -k 20 540 nerdctl run --rm --pull never --name "$name" \
  --runtime io.containerd.kata.v2 \
  --network "$NET" --dns 127.0.0.1 --add-host "ollama:$OLLAMA_IP" "${pins[@]}" \
  --memory 2g --cpus 2 \
  --read-only --tmpfs /tmp:size=512m \
  --user "$svc_uid:$svc_gid" --cap-drop ALL --security-opt no-new-privileges \
  "${mounts[@]}" -v "$out:/out:rw" \
  "${env_args[@]}" \
  "$VM_IMAGE" 9>&- 2>&1 | cap_output
vm_rc=${PIPESTATUS[0]}
set -e
# After a timeout kill the VM may still run under the containerd shim: remove it before reading /out.
nerdctl rm -f "$name" >/dev/null 2>&1 || true

case $vm_rc in
  0) log "run $run_id: VM exited" ;;
  124|137) log "run $run_id: VM killed by the 9-minute timeout (rc $vm_rc)" ;;
  *) log "run $run_id: VM failed (rc $vm_rc)" ;;
esac
patrol promote --out "$out" || log "warning: state.json not promoted"
[[ -f $out/DONE ]] || log "warning: run $run_id has no DONE; the app won't ingest it"
exit "$vm_rc"
