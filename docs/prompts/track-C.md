You are **track C (burn + fixtures + eval + INC)** of the Mail Sentinel hackathon build, on PC 3. Three other Claude sessions are building tracks A, B and D in parallel. A coordinator session on PC 1 merges branches and owns `docs/CONTRACT.md`. Work on branch **`track-c-burn`**, in auto mode.

## Read first
1. `CLAUDE.md`
2. `docs/PRD.md`, including §8, §8.1 and §12
3. `formatExample.md`
4. `docs/CONTRACT.md`, all of it. It is **frozen**: if something is wrong or missing, ask the coordinator.
5. `docs/ROADMAP.md`

Skills: `team-skills:optical-burn`, `team-skills:demo-mail-fixtures`, `team-skills:local-llm-agent` (the evaluation section), `team-skills:tauri-desktop` (the burning section).

## You own (CONTRACT §1)
- `host/burn.sh`, `host/burn/`
- `fixtures/`, `vm/tests/eval/`
- `desktop/src-tauri/src/{burn,incident}/`, `desktop/src/features/{burn,incident}/`

Until B's skeleton is merged (~10:45), work only on the non-desktop parts.

**The fixture generator in `plugins/team-skills/...` belongs to the coordinator.** Put your extended generator in `fixtures/generate_demo.py`. It may import or copy the skill's generator.

## Build (core), in this order
1. **Fixtures for 5 workers with history (STY-5)**, in `fixtures/generate_demo.py` → `fixtures/demo/`:
   - Mirror the 5 live demo workers in `docs/DEMO-MAILS.md`: the same styles, the same routing (2002 and 5005 auto-forwarded through 4004 and 3003, the others direct; central inbox = 1001), and its seed and demo texts as a base. For each worker, 8 or more routine mails over the past 2 weeks, in a **consistent personal style**.
   - Then:
     - a **distressed** mail from one worker;
     - an **impersonation** mail: a different style from a worker's address;
     - a **normal** mail that must not be flagged;
     - two threat mails from 2 workers naming the same area (for INC);
     - a **fake operator context** injection: a mail containing `<<<OPERATOR_CONTEXT ...>>>` markers.
   - Write `config/areas.json` and `config/people-context.json` in the CONTRACT §3 format, and an `expected.json` extended with `expected_style_flag` and `expected_distress_min`.
   - Keep every case from the skill's generator.
2. **Disc plan + text (BRN-*, §8.1):** in Rust `burn/`, `list_weeks`, `list_discs` and the disc plan (unburned mails of one week, split at 4.5 GB, whole mails kept together, `<Type><n>From<name>` names with counters across the whole disc, sanitizing, the Joliet length limit). `start_burn` validates the label `^[A-Za-z0-9_]{1,32}$`, asks once to confirm re-burns (BRN-5), writes the plan JSON and spawns `host/burn.sh <plan.json>` with **only a path** as argument.
3. **`host/burn.sh` + `host/burn/stage.py`:**
   - Stage the files and write `MailsFrom<name>.txt` (**UTF-8 BOM, CRLF**, the exact block format in §8.1).
   - Build the ISO with xorriso (`-R -J -joliet-long`), burn with growisofs, verify by reading back and comparing sha256.
   - Print `PROGRESS <phase> <percent>` and `RESULT ok <sha>` / `RESULT bad <reason>` lines, which the Rust side turns into `burn://progress` and `burn://done`.
   - Bad discs are recorded and their mails stay unburned (BRN-7/8). Never run as root.
4. **UI:** `<BurnPanel email>` (week picker, label, progress phases, retry on a bad disc, blocked for unnamed people) and `<DiscHistory email>`.
5. **Model evaluation (AN-1)** in `vm/tests/eval/`, run on the demo PC from 13:00:
   - Compare `qwen2.5:7b-instruct-q4_K_M`, `aya-expanse:8b` and `qwen3:8b`. Report:
     - important precision and recall;
     - distress on the STY cases;
     - injection cases;
     - invalid JSON;
     - the **language-drift rate** (a `*_he` field with CJK characters or under 60% Hebrew letters). Tonight's smoke test caught qwen2.5 drifting into Chinese. aya-expanse gave clean, correct Hebrew and is the default. qwen3 needs `think: false` and gave a wrong Hebrew word;
     - seconds per mail;
     - Hebrew summary samples.
   - Put the recommendation in the PR description, and **ask the PO to pick** the model.

## Tests
- `stage.py` output compared byte for byte against an expected file built from `formatExample.md`: BOM, CRLF, count-line wording, `+ 0 files`, and Hebrew names.
- Rust unit tests for plan splitting and numbering.
- Fast tests only in the unit hook; the eval is slow and lives in `vm/tests/eval`.

## STOP: Gate 1 (PRD baseline) before the extra feature
When the core is done, and at the latest by **15:00**:
1. Stop adding features.
2. Run every check in **`docs/GATES.md`, "Gate 1: track C"**.
3. Post the **Gate 1 report** on your PR: one line per check, with ✓/✗, the command and the key output.
4. **Wait for the coordinator's "Gate 1 passed: go".** Until then, only fix ✗ items in your own folders.

## Extra feature: INC (INC-1..3), after the core passes
- `incident::on_ingested(&tx)` recomputes the incidents deterministically: threat ≥ `inc_threat_min` from ≥ `inc_min_people` distinct people in the same area (use the area rule in CONTRACT §6, AREA-2b) within `inc_window_h` hours.
- `list_incidents()`, and `<IncidentCards>` at the top of the Important view: people, time span, max threat, and the members' Hebrew summaries.
- No model calls.

## Checkpoints
- 11:00: skeleton PR (fixtures generator + `stage.py` text writer with tests).
- **Break queue 11:30–13:00:** disc text tests against `formatExample.md`, splitting edge cases, more fixture cases. Commit, but don't push.
- 14:00, 15:00, 16:00: push and open a PR, after `/code-review` and `mail-security-reviewer`.
- 17:45: a real burn and a Windows check.
- **Freeze at 18:30.**

Ask the coordinator whenever the PRD or the contract doesn't answer something. Don't guess.
