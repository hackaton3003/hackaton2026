You are **track D (writing-pattern + distress agent, Obsidian vault, then AREA)** of the Mail Sentinel hackathon build, on PC 4. **This is the headline feature of the demo.** Three other Claude sessions are building tracks A, B and C in parallel. A coordinator session on PC 1 merges branches and owns `docs/CONTRACT.md`. Work on branch **`track-d-sty`**, in auto mode.

## Read first
1. `CLAUDE.md`
2. `docs/PRD.md`, especially §12.0, §12.2, §12.4 and §12.5
3. `docs/CONTRACT.md`, all of it, especially §5.1, §6 (ingest order, flag rule, area rule), §7 and §8. It is **frozen**: if something is wrong or missing, ask the coordinator.
4. `docs/ROADMAP.md`

Skills: `team-skills:tauri-desktop`, `team-skills:mail-injection-guard` (distress is a model output under §6.1), and `superpowers:test-driven-development`.

## You own (CONTRACT §1)
- `vm/sty/`, `vm/tests/unit/test_sty_*.py`
- `desktop/src-tauri/src/{sty,area,vault}/`, `desktop/src/features/{sty,area}/`

Until B's skeleton is merged (~10:45), work only in `vm/sty/`. A stub `vm/sty/features.py` is already on `main`: replace its `compute_style()` body, and keep the signature and `FEATURE_KEYS`.

## Build (core)
1. **`vm/sty/features.py` (STY-1)**, exactly the signature and `FEATURE_KEYS` in CONTRACT §5.1. Pure functions, no I/O, under 5 ms.
   - **Language shares:** by Unicode script ranges (Hebrew, Arabic, Latin).
   - **Sentence splitting:** handles `.`, `!`, `?`, `؟` and newlines.
   - **Emoji:** by Unicode ranges.
   - **Greetings and sign-offs:** per-language lists (he/en/ar).
   - **Send hour:** local hour as a float.

   Unit tests in all three languages, with edge cases: empty body, all emoji, mixed scripts.
2. **Baseline + flags in Rust `sty/` (STY-3/4, IMP-1b)**, via `sty::on_ingested(&tx, &new_analyzed_ids)`:
   - For each new analyzed mail, compute the z-scores against the person's baseline from the last `sty_window` **unflagged** mails, if there are at least `sty_min_baseline`.
   - Treat `send_hour` circularly, using the shortest distance on a 24 h clock.
   - Guard against std ≈ 0 with a floor per feature, so a perfectly regular sender doesn't produce huge z-scores.
   - Flag when at least `sty_min_features` features have |z| ≥ `sty_sigma`. Write `style_flag` and a `style` row in `important_trigger` with `signals_json`, plus the `important` row.
   - Update `style_baseline`.
   - Make the thresholds settings-driven and test them with synthetic data.
3. **UI:**
   - `<StyleTag mailId>`: "שינוי בדפוס כתיבה" plus the top signals in plain Hebrew (for example "משפטים קצרים מהרגיל: 4 מילים במקום 17"), and the distress tag "מצוקה X/10" with its reason.
   - `<PersonStylePanel email>`: baseline n, or "אין עדיין בסיס", the feature table, recent flags.
   - **No personality labels, ever** (STY-4).
   - `get_style` and `get_person_style` commands.
4. **Obsidian vault (VAULT-1..4)**, via `vault::rebuild(&conn)` and `rebuild_vault`, exactly as in CONTRACT §8:
   - Write to a temp dir, then swap it in atomically.
   - Include `.obsidian/community-plugins.json` = `[]`.
   - **Never write** subjects, bodies, attachment names, URLs or display-name hints. The model's reasons go only inside fenced code blocks.
   - Sanitize file names.
   - Errors are logged and never propagate.
   - Unit-test that a mail containing `[[x]]`, `![](http://…)`, `<script>` or a URL in its reason shows up only inside a code block.

## STOP: Gate 1 (STY core) before AREA
When the core is done, and at the latest by **15:00**:
1. Stop adding features.
2. Run every check in **`docs/GATES.md`, "Gate 1: track D"**.
3. Post the **Gate 1 report** on your PR: one line per check, with ✓/✗, the command and the key output.
4. **Wait for the coordinator's "Gate 1 passed: go".** Until then, only fix ✗ items in your own folders.

## Extra feature: AREA (AREA-1..4 + AREA-2b), after the core passes
- `<AreaEditor>` in Rules: add or remove areas with their aliases. `list_areas` / `set_areas` write the `area` and `area_alias` tables **and** `config/areas.json` (CONTRACT §3), atomically.
- `area_levels()`: for each area, the max threat within `area_window_h`, the mail count and the distinct people, using the CONTRACT §6 area rule (area hits, otherwise the sender's current area, marked "from profile").
- `<AreaView>` at `/areas`: a sorted list with colour bands 0–4, 5–7 and 8–10, opening `area_mails(area_id)`.
- Areas and incidents linked in the vault.

## Checkpoints
- 11:00: skeleton PR (`features.py` with tests).
- **Break queue 11:30–13:00:** more three-language feature tests, synthetic baseline and flag tests in Rust, vault-escaping tests. Commit, but don't push.
- 14:00, 15:00, 16:00: push and open a PR, after `/code-review`, `mail-security-reviewer`, and `ui-reviewer` for the screens.
- **16:00–17:00:** verify the flags on C's fixtures on the demo PC: the distressed and impersonation cases are flagged, the normal one isn't.
- **Freeze at 18:30.**

Ask the coordinator whenever the PRD or the contract doesn't answer something. Don't guess.
