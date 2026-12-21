# Gates: the PRD baseline works before anything is added on top

There are three stops. **A track doesn't start its extra §12 feature until its Gate 1 has passed.** Gate 2 and Gate 3 prove the whole system works with the plain PRD flow.

| Gate | When | Who checks | What it proves |
|---|---|---|---|
| **Gate 1**, per track | As soon as the track's core is done, at the latest by **15:00** | The track writes the report and the coordinator verifies it | The track's own PRD requirements work in isolation |
| **Gate 2**, whole system, fixture mode | **16:00–17:00** on the demo PC | The coordinator and the PO | PRD demo steps 1–4 (§1) work end to end, offline |
| **Gate 3**, live | **17:00–18:30** on the demo PC | The PO | The same, with live Gmail and a real disc |

**Exception:** track D's core *is* a §12 feature, STY, the headline. It runs from kickoff, and its Gate 1 guards AREA only. STY is never allowed to break the PRD baseline, and Gate 2 checks this.

## How a Gate 1 stop works
1. When the core is done, the track session **stops adding features**.
2. It runs every check in its section below and posts a **Gate 1 report** as a comment on its PR:
   - title "Gate 1 report: track X";
   - one line per check: ✓ or ✗, the command it ran, and the key output (counts, test summary).
3. It **waits**. Meanwhile it may only fix ✗ items or improve tests in its own folders.
4. The coordinator re-runs the commands on the merged `main` and replies **"Gate 1 passed: go"** or lists what's missing.
5. Only then does the track start its extra feature.

**Failing at 15:00** means the track gets no extra feature. It keeps fixing its core, and the coordinator moves help to it.

Every check runs on a dev PC unless it says *demo PC*. Unit tests mock Gmail and Ollama, which is test code and not a product mode (the PRD has no dev mode).

---

## Gate 1: track A (VM + host)
- [ ] `ruff check vm` is clean, and `python -m pytest vm/tests/unit -q` is green in under 10 s.
- [ ] **Pipeline over all fixtures** (a unit test with `analyze()` mocked):
  - every mail in `fixtures/demo/eml` ends up in `run.sqlite`;
  - the schema matches CONTRACT §4 (the test loads the DDL from `docs/CONTRACT.md`);
  - `person` and `week_start` match `expected.json` **100%** (PER-1/2, BRN-2);
  - keyword hits match 100%, including niqqud and tatweel (IMP-2);
  - `DONE` is written last.
- [ ] Unit tests for the **first run (IN-4)**, **the 404 fallback**, **newest-first with carry-over (IN-7)**, `GMAIL_REAUTH` (IN-9) and **fixture mode builds no Gmail client** (IN-8).
- [ ] **IN-2:** `grep -rnE --include='*.py' "\.(trash|delete|batchDelete|send|insert|import_)\(|drafts\(|labels\(\)" vm/ | grep -v "sys\.path\.insert("` finds nothing (Python code only; `sys.path.insert(` in tests is not a Gmail call). The only `.modify(` call is the UNREAD removal, and it comes after the analysis is stored.
- [ ] Prompt builder tests:
  - the nonce fence and the operator-context block;
  - all marker families are stripped from the `inject-fence` fixture;
  - the `Analysis` output is clamped.
- [ ] Extraction limits test: an over-limit file gets `not_read_too_large` and is still kept (AN-6).
- [ ] *Demo PC:*
  - `host/setup-host.sh` runs twice without errors;
  - `MAIL_SOURCE=fixtures host/run-once.sh` produces a run dir with `DONE` inside a Kata VM;
  - `curl https://example.com` from inside the VM fails.
- [ ] **SCHED (§3.1):** a unit-testable decision function in `run-once.sh` (or a helper it calls) covers these cases:
  - not due → no VM;
  - a pending request → run;
  - the cooldown is respected;
  - `next_run_at` is within [interval − jitter, interval + jitter];
  - invalid settings → defaults;
  - a stale `running`.
  *Demo PC:* 5 quick `host/run-now.sh` calls during a run give exactly **one** extra run afterwards.
- [ ] **INJ (PRD §12.7, CONTRACT §5.2):** `detect_injection()` unit tests in Hebrew, English and Arabic for every family, plus negative cases; under 5 ms per typical mail. Over all fixtures, every `inject-*` mail gets an `injection` row in `mail_trigger` and no seed or normal mail does.
- [ ] **SCHED-7/8:** the decision function covers a failed reachability check: no VM, the request is used up, and `last_check` and `next_run_at` are written. *Demo PC:* with the Gmail hosts blocked in nftables, "run now" gives `GMAIL_UNREACHABLE` within 10 s and no VM starts.
- [ ] `mail-security-reviewer` is clean on `vm/` and `host/`.

## Gate 1: track B (desktop core)
- [ ] `cargo check`, `cargo test` and `tsc --noEmit` are green.
- [ ] **Ingest test:** it builds a `run.sqlite` from the CONTRACT §4 DDL with sample rows in a temp dir, plus `DONE`, and checks:
  - after ingest, `app.sqlite` has the mails, triggers and `important` rows;
  - a second run with the same pending mail, now analyzed, **upserts** it (IN-7);
  - a run with `result='error', error_code='GMAIL_REAUTH'` shows up in `run_status()`.
- [ ] `npm run tauri dev` against a temp data dir holding that sample run. Screenshots in the report:
  - **Inbox** shows name or email, subject, date, summary line, tags and the burned badge (APP-1);
  - **detail** shows the summary, both scores with reasons, keyword hits, the plain-text body, the attachment list, and a pending state;
  - **Important** shows trigger tags with reasons (APP-2).
- [ ] **Warnings (IMP-4/5):**
  - a new important run shows the banner, sends the Hebrew notification and plays the sound;
  - the sound **repeats** at the set interval and **stops** after "mark handled" on every new mail;
  - handled mail stays, with its tag (IMP-7).
- [ ] **People:** an unnamed person shows the "needs a name" badge, and naming them updates every screen (PER-3/4).
- [ ] **Rules + Settings:** adding a keyword writes `config/keywords.json` in the CONTRACT §3 shape (atomically), and run status shows the last run and the pending count (APP-4).
- [ ] **SCHED:**
  - "run now" writes `run-request.json` atomically, and is disabled with a reason while `scheduler.json` says running or pending;
  - the interval and jitter are validated and mirrored into `settings.json`;
  - run status shows the next run time.
- [ ] **INJ:** a new migration adds `injection` to the `important_trigger` CHECK; ingest accepts it, the tag "ניסיון הטעיה" shows with its fixed reason, and it raises the banner, sound and push like any trigger.
- [ ] **SCHED-7:** a failed `last_check` shows its Hebrew reason in run status and next to "run now", and the button is enabled again.
- [ ] RTL: `dir="rtl"` everywhere, `dir="auto"` on mail blocks, and Hebrew, English and Arabic samples display correctly.
- [ ] `grep -rn dangerouslySetInnerHTML desktop/src` finds nothing used with mail content, and there's no remote URL in the CSP or fonts.
- [ ] `ui-reviewer` and `mail-security-reviewer` are clean.

## Gate 1: track C (burn + fixtures + eval)
- [ ] `python3 fixtures/generate_demo.py fixtures/demo` produces every original skill case **plus** the 5 workers with history and the STY, incident and fake-operator-context cases. `expected.json` is extended.
- [ ] **Disc text, byte exact:** a test compares `stage.py` output to an expected file built from `formatExample.md`. It covers:
  - the BOM `EF BB BF` and CRLF only (no lone `\n`);
  - the count-line wording, groups with zero left out, and `+ 0 files` with no file-name line;
  - `DD/MM/YYYY HH:MM`;
  - forwarded mail showing only the innermost text.
- [ ] Naming tests: `<Type><n>From<name>` with counters across the whole disc, in mail order; a Hebrew name; sanitizing of `/ \ : * ? " < > |`; the Joliet length limit.
- [ ] Plan tests:
  - only that week's **unburned** mail, Sunday to Saturday (BRN-2/4);
  - a split above 4.5 GB keeps whole mails together, and each disc gets its own `.txt` (BRN-6);
  - the label regex (BRN-3);
  - the re-burn confirmation (BRN-5);
  - unnamed people blocked (PER-3).
- [ ] *Demo PC:* `host/burn.sh` builds the ISO with xorriso. `osirrox` or a loop mount of the ISO shows the right files, and the `.txt` opens correctly. No real disc yet: that's Gate 3.
- [ ] **INJ-3:** the eval reports the `injection` trigger: 100% on `inject-*` fixtures, 0 on seeds and normal mails. Add negative fixtures (an ordinary mail that says "ignore my last mail", a newsletter about AI) and one Arabic and one Hebrew injection case.
- [ ] A failed-verify simulation records the disc as `bad`, leaves its mails unburned, and the UI offers a retry (BRN-7/8).
- [ ] `mail-security-reviewer` is clean, and `burn.sh` doesn't run as root (BRN-9).

## Gate 1: track D (STY core, which must pass before AREA)
- [ ] `vm/tests/unit/test_sty_*.py` is green: all `FEATURE_KEYS` returned; Hebrew, Arabic, English and mixed text; empty body; emoji; under 5 ms per mail.
- [ ] Rust tests with synthetic history:
  - no flag before `sty_min_baseline`;
  - a flag at ≥ `sty_min_features` features beyond `sty_sigma`;
  - a regular sender doesn't produce huge z-scores (std floor);
  - `send_hour` is circular;
  - flagged mails are left out of the baseline.
- [ ] A `style` trigger creates an `important` row, so the banner, sound and push fire through B's code (IMP-1b).
- [ ] Vault tests:
  - nothing from mail text appears outside code blocks (`[[x]]`, `![](http://…)`, `<script>`, URLs);
  - `.obsidian/community-plugins.json` is `[]`;
  - file names are sanitized;
  - the atomic swap works;
  - a failing write doesn't block ingest.
- [ ] `<StyleTag>` and `<PersonStylePanel>` screenshots: Hebrew signals with no personality wording, and "אין עדיין בסיס" for a new person.
- [ ] `mail-security-reviewer` and `ui-reviewer` are clean.

---

## Gate 2: whole system, fixture mode (demo PC, 16:00–17:00)
All four tracks merged on `main`. Then `MAIL_SOURCE=fixtures` with the real model, the real Kata VM and the real app.
- [ ] The timer or `host/run-now.sh` produces a run, and the app picks it up **without a restart** (APP-5).
- [ ] **PRD demo step 1:** every `threat-*` fixture is important, with the banner, notification and repeating sound. All `inject-*` fixtures are still important (§6.1).
- [ ] **Step 2:** mark handled. The sound stops, and the mail stays with the "handled" tag.
- [ ] **Step 3:** name a person, pick a week, and an ISO is built (the real burn is in Gate 3).
- [ ] Hebrew summaries are readable. Run `eval-runner`: deterministic checks 100%, important recall on `threat-*` 100%, invalid JSON 0.
- [ ] **The baseline isn't broken by the additions:**
  - with no areas, no profiles and no ntfy topic, every PRD screen still works;
  - the STY flags match `expected.json` (distressed and impersonation flagged, normal not).
- [ ] `mail-security-reviewer` on all of `main` is clean.

**If Gate 2 fails, all four tracks stop their extra features and fix the PRD flow first.**

## Gate 3: live (demo PC, 17:00–18:30)
- [ ] The first live run records the history id only (IN-4). A test mail sent afterwards appears within one cycle, and it's UNREAD → read in Gmail only after analysis (IN-2).
- [ ] Forwarded mail (2002 → 4004 → 1001) is attributed to 2002 through 4004; direct mail (6006) to 6006 (PER-1).
- [ ] The seed mails are analyzed, and each worker's `<PersonStylePanel>` shows a baseline.
- [ ] **A real DVD:** burn, verify by reading back, record the disc as `ok`, give its mails the burned badge (BRN-8), then open it **on a Windows PC**: Hebrew file names, and the `.txt` in Notepad.
- [ ] The demo script in `docs/DEMO-MAILS.md` was rehearsed once, live.

**Freeze at 18:30.** After the freeze, only fixes for failed Gate 3 items are allowed.
