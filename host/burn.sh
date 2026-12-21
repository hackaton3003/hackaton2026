#!/usr/bin/env bash
# Burn one disc of a burn plan (PRD §8, BRN-1..9; docs/CONTRACT.md §7).
#
#   host/burn.sh PLAN.json
#
# The desktop app writes the plan ($DATA/app/burn/<plan_id>.json, format in host/burn/stage.py) and runs
# this script as the operator, never as root (BRN-9: /dev/sr0 access comes from the cdrom group). The app
# starts it in its own process group and cancels by sending SIGTERM to that group.
#
# stdout, one item per line:
#   PROGRESS <staging|iso|burn|verify> <percent>
#   RESULT ok <iso_sha256>        the disc was burned and read back identical (BRN-8)
#   RESULT bad <reason>           reason: root, plan_missing, workdir, plan_invalid, missing_tool,
#                                 iso_failed, too_large, no_blank_disc, burn_failed, verify_failed, cancelled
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

finish() {  # finish ok <sha> | finish bad <reason>
  trap - TERM INT
  if [[ -n $WORK && ${BURN_ISO_ONLY:-0} != 1 ]]; then rm -rf -- "$WORK"; fi
  if [[ $1 == ok ]]; then echo "RESULT ok $2"; exit 0; fi
  echo "RESULT bad $2"; exit 1
}
trap 'finish bad cancelled' TERM INT

# Turn "12.3% done" (xorriso) and "( 12.3%)" (growisofs) into "PROGRESS <phase> 12"; other lines to stderr.
progress() {
  local phase=$1 last=-1 line p
  tr '\r' '\n' | while IFS= read -r line; do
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
[[ $PLAN == *.json && -f $PLAN ]] || finish bad plan_missing
need=(python3 xorriso)
[[ ${BURN_ISO_ONLY:-0} == 1 ]] || need+=(growisofs)
for tool in "${need[@]}"; do
  command -v "$tool" >/dev/null 2>&1 || { echo "missing tool: $tool" >&2; finish bad missing_tool; }
done

WORK="${PLAN%.json}.d"
rm -rf -- "$WORK" && mkdir -p -- "$WORK" || finish bad workdir

# 1. staging: MailsFrom<name>.txt + the path list; attachments stay where they are
echo "PROGRESS staging 0"
python3 -I "$HERE/burn/stage.py" "$PLAN" "$WORK" >"$WORK/payload_bytes" || finish bad plan_invalid
LABEL=$(<"$WORK/label")
DEVICE=$(<"$WORK/device")
# stage.py checked it; again here, as growisofs -Z must never be aimed at a disk (BRN-9).
# MS_BURN_TEST=1 (host/burn/tests only): stage.py allows a plain file in $DATA/app/burn instead.
if [[ ${MS_BURN_TEST:-0} == 1 ]]; then
  [[ $DEVICE == "$MAIL_SENTINEL_DATA"/app/burn/* && ! -L $DEVICE ]] || finish bad plan_invalid
else
  [[ $DEVICE =~ ^/dev/sr[0-9]{1,2}$ ]] || finish bad plan_invalid
fi
ISO="$WORK/disc.iso"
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

# 3. burn: only onto a blank disc
echo "PROGRESS burn 0"
toc=$(xorriso -outdev "$DEVICE" -toc 2>&1)
# Only the first status line is xorriso's own: later lines print the inserted disc's volume id, which
# can hold a newline and a fake "Media status : is blank" line of its own.
status=$(grep -m1 '^Media status :' <<<"$toc" || true)
[[ $status =~ ^Media\ status\ :\ is\ blank(\ |$) ]] || { printf '%s\n' "$toc" >&2; finish bad no_blank_disc; }
growisofs -dvd-compat -Z "$DEVICE=$ISO" 2>&1 | progress burn || finish bad burn_failed
echo "PROGRESS burn 100"

# 4. verify: read the disc back and compare sha256 with the ISO
echo "PROGRESS verify 0"   # before verify.py, which may wait up to 90 s for the drive
python3 -I "$HERE/burn/verify.py" "$DEVICE" "$ISO" | tee "$WORK/verify.out" | grep --line-buffered '^PROGRESS '
[[ ${PIPESTATUS[0]} == 0 ]] || finish bad verify_failed
sha=$(tail -n 1 -- "$WORK/verify.out")
[[ $sha =~ ^[0-9a-f]{64}$ ]] || finish bad verify_failed
finish ok "$sha"
