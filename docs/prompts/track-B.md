You are **track B (desktop core + PUSH)** of the Mail Sentinel hackathon build, on PC 2. Three other Claude sessions are building tracks A, C and D in parallel. A coordinator session on PC 1 merges branches and owns `docs/CONTRACT.md`. Work on branch **`track-b-desktop`**, in auto mode.

## Read first
1. `CLAUDE.md`
2. `docs/PRD.md`, including §12
3. `docs/CONTRACT.md`, all of it. It is **frozen**: if something is wrong or missing, ask the coordinator.
4. `docs/ROADMAP.md`

Skills: `team-skills:tauri-desktop`, plus the `ui-ux-pro-max` plugin skills for the visual design before you build the screens.

## You own (CONTRACT §1)
`desktop/` **except** `src-tauri/src/{burn,incident,sty,area,vault}/` and `src/features/{burn,incident,sty,area}/`. You also own the shared files: the migration, `lib.rs`, `App.tsx`, `types.ts` and `strings.he.ts`.

## Priority 1: skeleton PR by 10:45
Tracks C and D are waiting for it. Include:
- A Tauri 2 + React + TypeScript + Tailwind + shadcn/ui project in `desktop/`, Hebrew, `dir="rtl"`, with local Noto Sans Hebrew and Arabic fonts.
- The migration `src-tauri/migrations/001_init.sql`, containing **exactly** the CONTRACT §6 `app.sqlite` DDL, and code to apply it.
- **Every command** in CONTRACT §7 registered in `lib.rs`. For the commands owned by C and D, create stub modules in their folders (`burn/mod.rs`, `incident/mod.rs`, `sty/mod.rs`, `area/mod.rs`, `vault/mod.rs`) whose functions return `Err("not implemented")`. Also create the ingest hook stubs `sty::on_ingested`, `incident::on_ingested` and `vault::rebuild`, which do nothing.
- **Every UI slot** in CONTRACT §7 mounted, with stub components in `src/features/{sty,area,incident,burn}/` that render nothing. Also the `/areas` route and its nav item.
- Per-feature `types.ts` and `strings.he.ts` files, re-exported from the root files.
- `cargo check` and `tsc --noEmit` passing.

Push it and tell the coordinator, who merges it right away.

## Build (core)
- **Ingest (APP-5):** watch `$DATA/runs/`. On `DONE`, ingest one transaction per run, in the order given in CONTRACT §6 "Ingest order" (calling D's and C's hooks), then emit `mail://ingested`. Upsert pending mails by `gmail_id`. Show `run://error` for failed runs (`GMAIL_REAUTH` → "re-authorize Gmail").
- **Inbox + detail (APP-1):** mail as plain text only, `dir="auto"` on each block, attachments as metadata only.
- **Important (APP-2, IMP-4..7):** trigger tags with their reasons, including `distress` and `style` (the `style` tag comes from D's `<StyleTag>`). Mark handled. Banner, a Hebrew desktop notification, and a sound repeating every `sound_interval_min` until nothing new is unhandled (rodio timer in Rust).
- **People (PER-3/4, PROF-1/2):** list people with the "needs a name" badge, edit names, and the **profile form**: current area from `list_areas()` and notes with the 500-character limit and the hint text in CONTRACT §7. Mount C's `<BurnPanel>` and `<DiscHistory>` and D's `<PersonStylePanel>`.
- **Rules + Settings (APP-4):** keywords; mount D's `<AreaEditor>`; sound interval; run status; the STY, AREA and INC thresholds from the `settings` table.
- **Config writers:** `keywords.json`, `settings.json` and `people-context.json`, exactly as in CONTRACT §3, written atomically (temp file + rename). **D writes `areas.json`.**

## STOP: Gate 1 (PRD baseline) before the extra feature
When the core is done, and at the latest by **15:00**:
1. Stop adding features.
2. Run every check in **`docs/GATES.md`, "Gate 1: track B"**.
3. Post the **Gate 1 report** on your PR: one line per check, with ✓/✗, the command and the key output.
4. **Wait for the coordinator's "Gate 1 passed: go".** Until then, only fix ✗ items in your own folders.

## Extra feature: PUSH (PUSH-1..4), after the core passes
- After an ingest with `new_important > 0`, POST `https://ntfy.sh/<ntfy_topic>` from Rust (reqwest, rustls), with a body like `Mail Sentinel: <n> מיילים חשובים חדשים` and nothing else.
- Settings shows the topic and a QR code (generated locally), plus a "test push" button (`push_test`). **The topic is editable**, so the PO can paste the topic the phone already subscribed to. Validate it against `^[a-z0-9_-]{16,64}$`, and save it through `set_settings`. The default is the random one generated on the first start.
- Emit `push://result`. A failure must never block the warnings.
- The only allowed host is `ntfy.sh`.

## Security
Never use `dangerouslySetInnerHTML` with mail content, never load remote content, never open attachments, and keep capabilities minimal (tauri-desktop skill).

## Checkpoints
- 10:45 skeleton.
- 11:00–11:30 rebase after merges.
- **Break queue 11:30–13:00:** empty, loading and error states, RTL checks of the shadcn components, ingest tests over a sample `run.sqlite`. Commit, but don't push.
- 14:00, 15:00, 16:00: push and open a PR, after `/code-review` and `mail-security-reviewer`. Run `ui-reviewer` after each screen.
- **Freeze at 18:30.**

Ask the coordinator whenever the PRD or the contract doesn't answer something. Don't guess.
