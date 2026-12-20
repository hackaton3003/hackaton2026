---
name: tauri-desktop
description: Build the Mail Sentinel Linux desktop app with Tauri 2, React, Tailwind and shadcn/ui, Hebrew-only with a right-to-left layout. Covers the four screens (Inbox, Important, People + Burn, Rules + Settings), ingesting finished runs into SQLite, warnings (banner, notification, sound repeating until handled), naming people, and the burn flow with progress events. Use when working in desktop/, adding a screen, a Tauri command, permissions or capabilities, or when the app doesn't update after a VM run. Spec: docs/PRD.md section 7.
---

# Tauri 2 desktop app

## Setup
```
npm create tauri-app@latest desktop -- --template react-ts
cd desktop && npm i && npx shadcn@latest init
# Ubuntu 24.04 build deps: libwebkit2gtk-4.1-dev, libayatana-appindicator3-dev, librsvg2-dev, build-essential
npm run tauri dev
```
Use the `ui-ux-pro-max` plugin skills for the visual design before building screens.

## Hebrew and RTL (PRD 7)
- Set `<html lang="he" dir="rtl">`. All interface text is in Hebrew, kept in one file (`src/strings.he.ts`) with no hard-coded strings in components.
- Use Tailwind logical utilities (`ms-*`, `me-*`, `ps-*`, `pe-*`, `start-*`, `end-*`, `text-start`) rather than left and right. Check the shadcn components in RTL, since dropdowns, sheets and toasts need `dir`.
- Mail content can be English, Hebrew or Arabic: render each text block with `dir="auto"`. Use a font with Hebrew and Arabic coverage (for example Noto Sans Hebrew plus Noto Sans Arabic, bundled locally with no remote font loading).
- Dates are shown as `DD/MM/YYYY HH:MM`.

## Architecture
- **Rust side (`src-tauri/`)** owns the data in `/var/lib/mail-sentinel/app/app.sqlite` (rusqlite):
  - It watches `/var/lib/mail-sentinel/runs/` (`notify` crate). When a run dir gets `DONE`, it validates the per-run DB, ingests it, marks the run as ingested and emits `mail://ingested {new, new_important}` (APP-5).
  - It writes `config/keywords.json` and `config/settings.json`, which the VM reads on its next run.
  - Only Rust reads files; the webview gets data through commands.
- **Commands** (typed, `#[tauri::command]`, with serde structs mirrored in `src/types.ts`):
  - `list_mails(page, filter)`, `get_mail(id)`
  - `list_important()`, `mark_handled(mail_id)`
  - `list_people()`, `set_person_name(email, name)`
  - `list_weeks(person)`, which returns unburned weeks with mail counts and bytes
  - `start_burn(person, week_start, label, confirm_reburn)`, `cancel_burn()`, `list_discs(person)`
  - `get_keywords()`, `set_keywords(list)`, `get_settings()`, `set_settings(s)`, `run_status()`
- **Events:** `mail://ingested`, `burn://progress {phase, percent}`, `burn://done {ok, disc_id}`, `run://error {code, message}`. Run errors include `GMAIL_REAUTH`.

## Screens (APP-1..APP-4)
1. **Inbox + mail detail:**
   - The list is newest first, showing the person's name (or their email with a "needs a name" badge), subject, date, the first line of the summary, important tags and a burned badge.
   - The detail view shows the Hebrew summary, urgency and threat with reasons, keyword hits, the body as text, the attachment list (metadata only), the attribution method and any pending-analysis state.
2. **Important:** all important mail with trigger tags (`threat 8/10`, `urgency 7/10`, `keyword: X`) and their reasons, plus a "mark handled" button. Handled mail stays with a tag.
3. **People + Burn:**
   - People list with names that can be edited.
   - Per person: unburned weeks, Sunday to Saturday.
   - The burn dialog takes the label, warns once if any mail is already burned (BRN-5), and shows the phases and progress. A failure offers "insert a new disc and retry" (BRN-7).
   - Disc history.
   - Burning is disabled for unnamed people.
4. **Rules + Settings:** the keyword list, the sound repeat interval, and run status (last run, result, error, pending count).

## Warnings (IMP-4, IMP-5)
When `mail://ingested` reports `new_important > 0`:
1. **Banner:** a top banner with the count and a link to the Important view.
2. **Desktop notification:** `tauri-plugin-notification` (Rust) and `@tauri-apps/plugin-notification` (JS), with the text in Hebrew.
3. **Sound:** play a bundled `alert.ogg` and **repeat it every `settings.sound_interval` minutes while any important mail is unhandled**. Use a Rust timer with the `rodio` crate, so it keeps playing while the window is minimized. It stops when the unhandled count reaches 0.

## Burning
`start_burn` spawns `host/burn.sh` (or a sidecar in `bundle.externalBin` run through `tauri-plugin-shell` `app.shell().sidecar(name)`, with a `shell:allow-spawn` capability that has `"sidecar": true`). Arguments are ids only: never pass mail-derived strings on the command line, and pass the label only after validation. The disc format and rules are in [[optical-burn]].

## Security
- Render mail bodies as **plain text**. Never `dangerouslySetInnerHTML` mail content, and never load remote content.
- Never open attachments from the app.
- Keep capabilities minimal: no arbitrary `shell:allow-execute`, and no fs scope beyond `/var/lib/mail-sentinel`.

## Performance
Linux uses WebKitGTK. Virtualize long lists (`@tanstack/react-virtual`), paginate in Rust, and avoid heavy blur and backdrop effects.
