---
name: optical-burn
description: Burn one named person's mail from one Sunday-to-Saturday week to DVD±R in the product owner's disc format (MailsFrom<name>.txt plus attachments named Image/Video/PDF/File<n>From<name>, no .eml files). Covers writing the text file (UTF-8 with BOM, CRLF), packing and splitting at about 4.5 GB, building the ISO with xorriso, burning, read-back verification, bad discs and burn records. Use when working on the burn feature, host/burn.sh, disc contents, or when a burn or verification fails. Spec: docs/PRD.md section 8.
---

# Burning mail to DVD

## Rules (BRN-1..BRN-9)
- **One person per disc**, and only a **named** person; burning an unnamed one is blocked (PER-3).
- **One Sunday-to-Saturday week per disc**, by original send time in operator local time ([[mail-forensics]]).
- Burn **only that week's unburned mail**. Mail that arrives later in a burned week goes on a new disc. Re-burning already-burned mail needs **one confirmation per burn**.
- The operator types the **disc label**: it must match `^[A-Za-z0-9_]{1,16}$`, used exactly as typed. Reject anything else, with a Hebrew error message.
- If a week doesn't fit, split it across discs, keeping whole mails together and giving each disc its own `.txt`. The text doesn't say "disc 1 of 2".
- Mail is burned only after **read-back verification**. On failure, record the disc as `bad`, keep its mails unburned and ask for a new blank disc.
- Never run as root. Use the `cdrom` group for `/dev/sr0`.

## Disc contents (PRD 8.1, from formatExample.md)
**No .eml files.** The disc holds only:
```
/MailsFrom<name>.txt
/Image1From<name>.jpg  /Image2From<name>.png  /Video1From<name>.mp4  /PDF1From<name>.pdf  /File1From<name>.docx ...
```
- `<name>` is the operator-set name (Hebrew allowed). Sanitize it and every file name: remove `/ \ : * ? " < > |` and control characters, and trim spaces and dots at the ends.
- Type groups by MIME type: `image/*` is Image, `video/*` is Video, `application/pdf` is PDF, and everything else is File. Each group is numbered separately from 1 across the whole disc, in mail order. Keep the original extension, lower-cased; if there's none, use the one guessed from the MIME type, or none.

### MailsFrom<name>.txt
UTF-8 **with BOM**, **CRLF** line endings, mails in ascending original send time, and a `==========` line after each block:
```
mail FROM: <name>
date and time: DD/MM/YYYY HH:MM
+ 2 pictures + 1 PDFs
Image3From<name>.jpg, Image4From<name>.jpg, PDF1From<name>.pdf

Details Gmail Added
<every header exactly as received in the central inbox, in original order, unfolded as stored>

THE MAIL ITSELF
<body_text: the original sender's text only>
==========
```
- Count line order and wording: `+ N pictures`, `+ N videos`, `+ N PDFs`, `+ N other files`, leaving out groups with N = 0. With no attachments at all, the line reads `+ 0 files` and the file-name line is left out.
- `date and time` is the original send time in local time, 24-hour clock, for example `13/12/2026 09:41`.
- Write it like this:
  ```python
  text = "\r\n".join(lines)
  path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
  ```
  First normalize any lone `\n` or `\r` in headers and the body to `\r\n`.

## Capacity and packing
DVD±R single layer is 2,295,104 sectors × 2048 bytes = 4,700,372,992 bytes. Pack payload to **at most 4.5 GB**. Add whole mails (text block plus attachments) in date order until the next one wouldn't fit, then start the next disc. A single mail larger than 4.5 GB can't be burned, so report it to the operator. Check with `xorriso -as mkisofs ... -print-size` before burning.

## Build, burn, verify
```bash
# Rock Ridge + Joliet with long names (Hebrew file names on Windows), files > 4 GiB allowed
xorriso -as mkisofs -iso-level 3 -R -J -joliet-long -input-charset utf-8 \
  -V "$LABEL" -o disc.iso staging/

xorriso -outdev /dev/sr0 -toc          # blank media present?
growisofs -dvd-compat -Z /dev/sr0=disc.iso

size=$(stat -c %s disc.iso)
head -c "$size" /dev/sr0 | sha256sum   # must equal: sha256sum disc.iso
```
Joliet names are limited to 103 characters with `-joliet-long`. Keep `<Type><n>From<name>.<ext>` under that, shortening `<name>` if needed. Before the demo, open a test disc on a Windows PC to check the Hebrew file names and text (PRD risk table).

## Records
- `disc` (label, person, week_start, status `ok` or `bad`, burned_at, iso_sha256)
- `disc_mail` (disc, mail), written only when status is `ok`

The People + Burn screen shows the disc history from these.

## Running from the app
The desktop app runs `host/burn.sh` (or a sidecar) and streams progress as events. growisofs prints percentage lines; the steps are `staging`, `iso`, `burn`, `verify` and `done`. See [[tauri-desktop]].
