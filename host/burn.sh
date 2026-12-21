#!/usr/bin/env bash
# Burn one disc of a burn plan (PRD §8, BRN-1..9; docs/CONTRACT.md §7).
#
#   host/burn.sh PLAN.json        PLAN.json must be $DATA/app/burn/<plan_id>.json
#
# The desktop app writes the plan ($DATA/app/burn/<plan_id>.json, format in host/burn/stage.py) and runs
# this script as the operator, never as root (BRN-9: /dev/sr0 access comes from the cdrom group). The app
# starts it in its own process group and cancels by sending SIGTERM to that group.
#
# stdout, one item per line:
#   PROGRESS <staging|iso|burn|verify> <percent>
#   RESULT ok <iso_sha256>        the disc was burned and read back identical (BRN-8)
#   RESULT bad <reason>           reason: root, plan_missing, workdir, plan_invalid, missing_tool,
#                                 iso_failed, too_large, no_blank_disc, burn_failed, verify_failed,
#                                 reinsert_disc, cancelled, busy
#
# One burn.sh at a time: it holds an flock on $DATA/app/burn/burn.lock (any plan) and on
# <plan_id>.lock (this plan) until it exits. A second one answers "RESULT bad busy" and touches nothing.
# The app asks the plan's lock whether a burn.sh still runs on it (burn/run.rs plan_in_use).
#
# reinsert_disc: the disc was burned, but the drive reported no medium for 90 s during the read-back
# (growisofs ejects and reloads the tray, and a slim drive can't pull it back in). The disc is probably
# fine, so this is not a bad disc yet: the work dir is kept, and running this script again with the same,
# unchanged plan file skips straight to the verify step (the app's "push the tray in, then retry").
# Anything else (tool output, errors) goes to stderr, for the log.
#
# BURN_ISO_ONLY=1 stops after the ISO and keeps it, printing "ISO <path>" instead of a RESULT line.
# It's for the Gate 1 check on the demo PC (inspect the ISO with osirrox or a loop mount, no disc).
set -uo pipefail
umask 077   # the work dir, the .txt and the ISO hold mail: readable by the operator only

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PLAN=${1:-}
WORK=""
DVD_BYTES=4700372992   # DVD±R single layer: 2,295,104 sectors x 2048 bytes

KEEP_WORK=0
finish() {  # finish ok <sha> | finish bad <reason>
  trap - TERM INT
  if [[ -n $WORK && ${BURN_ISO_ONLY:-0} != 1 && $KEEP_WORK != 1 ]]; then rm -rf -- "$WORK"; fi
  if [[ $1 == ok ]]; then echo "RESULT ok $2"; exit 0; fi
  echo "RESULT bad $2"; exit 1
}
# A cancel after growisofs finished must not throw a written disc away: keep the ISO, so the same plan
# can be verified again (reinsert_disc). Before that, it is a plain cancel.
on_term() {
  if [[ -n $WORK && -f $WORK/burned ]]; then KEEP_WORK=1; finish bad reinsert_disc; fi
  finish bad cancelled
}
trap on_term TERM INT

# Turn "12.3% done" (xorriso) and "( 12.3%)" (growisofs) into "PROGRESS <phase> 12"; other lines to stderr.
# GNU tr block-buffers into a pipe: stdbuf -oL makes each line arrive at once, or the bar would freeze.
LINEBUF=()
command -v stdbuf >/dev/null 2>&1 && LINEBUF=(stdbuf -oL)
progress() {
  local phase=$1 last=-1 line p
  "${LINEBUF[@]}" tr '\r' '\n' | while IFS= read -r line; do
    if [[ $line =~ \(\ *([0-9]+)(\.[0-9]+)?%\) || $line =~ ([0-9]+)(\.[0-9]+)?%\ done ]]; then
      p=${BASH_REMATCH[1]}
      if (( p != last && p <= 100 )); then echo "PROGRESS $phase $p"; last=$p; fi
    elif [[ -n $line ]]; then
      printf '%s\n' "$line" >&2
    fi
  done
}

if [[ $(id -u) -eq 0 ]]; then echo "RESULT bad root"; exit 1; fi
[[ -z ${MAIL_SENTINEL_DATA:-} || $MAIL_SENTINEL_DATA == /* ]] || finish bad plan_invalid
DATA=${MAIL_SENTINEL_DATA:-/var/lib/mail-sentinel}
[[ $PLAN == *.json && -f $PLAN ]] || finish bad plan_missing
# $DATA/app/burn/<plan_id>.json only (stage.py also checks the name is the plan's own plan_id).
[[ ! -L $PLAN && $(basename -- "$PLAN") =~ ^[0-9]{8}T[0-9]{6}Z-[0-9]{1,6}\.json$ ]] || finish bad plan_invalid
BURN_DIR="$DATA/app/burn"
plan_dir=$(realpath -e -- "$(dirname -- "$PLAN")" 2>/dev/null)
burn_dir=$(realpath -e -- "$BURN_DIR" 2>/dev/null)
[[ -n $plan_dir && $plan_dir == "$burn_dir" ]] || finish bad plan_invalid
# Only the operator may have written the plan and the burn dir: $DATA/app is group-writable for the
# mailsentinel service user, which could otherwise swap in a burn dir, a plan or a work dir of its own.
private() {  # owned by us, not a symlink, no group or other write bit
  [[ -e $1 && ! -L $1 && -O $1 ]] && (( (8#$(stat -c %a -- "$1") & 8#022) == 0 ))
}
private "$BURN_DIR" && private "$PLAN" || { echo "plan or $BURN_DIR is not the operator's own" >&2; finish bad plan_invalid; }
need=(python3 xorriso flock)
[[ ${BURN_ISO_ONLY:-0} == 1 ]] || need+=(growisofs)
for tool in "${need[@]}"; do
  command -v "$tool" >/dev/null 2>&1 || { echo "missing tool: $tool" >&2; finish bad missing_tool; }
done

# Single instance, before anything is written. The locks go with the process (also when it is killed), and
# the children (xorriso, growisofs) inherit them, so a lock outlives burn.sh only while a child still runs.
exec 8>>"$BURN_DIR/burn.lock" && flock -n 8 || { echo "another burn.sh is running" >&2; finish bad busy; }
exec 9>>"${PLAN%.json}.lock" && flock -n 9 || { echo "this plan is already being burned" >&2; finish bad busy; }

WORK="${PLAN%.json}.d"
ISO="$WORK/disc.iso"
plan_sha=$(sha256sum -- "$PLAN" | cut -d' ' -f1)
iso_sha() { sha256sum -- "$ISO" | cut -d' ' -f1; }

verify() {  # 4. verify: read the disc back and compare sha256 with the ISO
  echo "PROGRESS verify 0"   # before verify.py, which may wait up to 90 s for the drive
  python3 -I "$HERE/burn/verify.py" "$DEVICE" "$ISO" | tee "$WORK/verify.out" | grep --line-buffered '^PROGRESS '
  local rc=${PIPESTATUS[0]}
  if [[ $rc == 3 ]]; then KEEP_WORK=1; finish bad reinsert_disc; fi
  [[ $rc == 0 ]] || finish bad verify_failed
  local sha
  sha=$(tail -n 1 -- "$WORK/verify.out")
  [[ $sha =~ ^[0-9a-f]{64}$ ]] || finish bad verify_failed
  finish ok "$sha"
}

# After reinsert_disc: the same plan, burned already, its ISO kept unchanged: verify only.
# $WORK/burned holds "<plan sha256> <ISO sha256>", written right after growisofs succeeded.
if [[ ${BURN_ISO_ONLY:-0} != 1 && -f $WORK/burned && -s $ISO ]] && private "$WORK" && private "$WORK/burned"; then
  read -r was_plan was_iso < "$WORK/burned"
  if [[ $was_plan == "$plan_sha" && $was_iso =~ ^[0-9a-f]{64}$ ]]; then
    [[ $(iso_sha) == "$was_iso" ]] || finish bad verify_failed
    DEVICE=$(<"$WORK/device")
    [[ $DEVICE =~ ^/dev/sr[0-9]{1,2}$ ]] || finish bad plan_invalid
    verify
  fi
fi

# No -p: if something made $WORK again between rm and mkdir, this fails instead of using it.
rm -rf -- "$WORK" && mkdir -m 0700 -- "$WORK" || finish bad workdir

# 1. staging: MailsFrom<name>.txt + the path list + private, sha256-checked copies of the attachments
echo "PROGRESS staging 0"
python3 -I "$HERE/burn/stage.py" "$PLAN" "$WORK" >"$WORK/payload_bytes" || finish bad plan_invalid
# The plan stage.py read is the plan hashed above (a resume compares against this hash).
[[ $(sha256sum -- "$PLAN" | cut -d' ' -f1) == "$plan_sha" ]] || finish bad plan_invalid
LABEL=$(<"$WORK/label")
DEVICE=$(<"$WORK/device")
# stage.py checked it; again here, as growisofs -Z must never be aimed at a disk (BRN-9).
[[ $DEVICE =~ ^/dev/sr[0-9]{1,2}$ ]] || finish bad plan_invalid
echo "PROGRESS staging 100"

# 2. iso: Rock Ridge (-r resets owner and setuid bits; -file-mode/-dir-mode also fix the rest, so no
#    mode from the VM-written files reaches the disc) + Joliet long names (Hebrew file names on Windows), ISO level 3 for files > 4 GiB.
#    -joliet-utf16 keeps characters outside the BMP (emoji) instead of turning them into "_", so the
#    names listed in the .txt match the files Windows shows.
echo "PROGRESS iso 0"
xorriso -as mkisofs -iso-level 3 -r -file-mode 0444 -dir-mode 0555 -J -joliet-long -joliet-utf16 -input-charset utf-8 -V "$LABEL" \
  -graft-points -path-list "$WORK/graft.list" -o "$ISO" 2>&1 | progress iso || finish bad iso_failed
[[ -s $ISO ]] || finish bad iso_failed
(( $(stat -c %s -- "$ISO") <= DVD_BYTES )) || finish bad too_large
echo "PROGRESS iso 100"
if [[ ${BURN_ISO_ONLY:-0} == 1 ]]; then trap - TERM INT; echo "ISO $ISO"; exit 0; fi
# The ISO holds everything now: drop the plaintext .txt and attachment copies, so a work dir kept
# after reinsert_disc holds the ISO only.
rm -rf -- "$WORK/root" "$WORK/att" "$WORK/graft.list"

# 3. burn: only onto a blank disc
echo "PROGRESS burn 0"
toc=$(xorriso -outdev "$DEVICE" -toc 2>&1)
# Only the first status line is xorriso's own: later lines print the inserted disc's volume id, which
# can hold a newline and a fake "Media status : is blank" line of its own.
status=$(grep -m1 '^Media status :' <<<"$toc" || true)
[[ $status =~ ^Media\ status\ :\ is\ blank(\ |$) ]] || { printf '%s\n' "$toc" >&2; finish bad no_blank_disc; }
growisofs -dvd-compat -Z "$DEVICE=$ISO" 2>&1 | progress burn || finish bad burn_failed
echo "$plan_sha $(iso_sha)" > "$WORK/burned"
echo "PROGRESS burn 100"

verify
