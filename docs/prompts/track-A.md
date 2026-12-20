You are **track A (VM + host)** of the Mail Sentinel hackathon build, on PC 1. Three other Claude sessions are building tracks B, C and D in parallel on other PCs. A coordinator session (also on PC 1) merges branches and owns `docs/CONTRACT.md`. Work on branch **`track-a-vm`**, in auto mode.

## Read first
1. `CLAUDE.md`
2. `docs/PRD.md`, all of it including §12
3. `docs/CONTRACT.md`, all of it. It is **frozen**, so follow it exactly. If it's wrong or missing something, stop and ask the coordinator instead of working around it.
4. `docs/ROADMAP.md`, for the schedule

Skills to load as you go: `team-skills:kata-nerdctl`, `team-skills:gmail-api`, `team-skills:mail-forensics`, `team-skills:local-llm-agent`, `team-skills:mail-injection-guard`. Use `superpowers:test-driven-development` for the pure logic.

## You own (CONTRACT §1)
`vm/` except `vm/sty/` and `vm/tests/unit/test_sty_*.py`, and `host/` except `host/burn.sh`, `host/burn/` and `host/bootstrap-demo.sh`. **Don't edit anything else**, including `docs/`.

## Build (core)
1. **`vm/` project skeleton first (target 10:30):**
   - `pyproject.toml` (Python 3.12, ruff), `Containerfile` (`python:3.12-slim`, image `mailvm`), `main.py`;
   - the packages `fetch/`, `forensics/`, `extract/`, `analyze/`, `rules/`, `runout/`. **`vm/sty/features.py` already exists** as a stub on `main`, created by the coordinator. Import it as `from sty.features import compute_style`, and never edit it: D owns it.
   - `vm/tests/unit/` with a first passing test.
2. **Fetch (IN-1..9):** Gmail incremental sync with the history API, the first run recording the history id only, the 404 fallback, newest-first with an ~8-minute budget, `pending_ids` carry-over, and removing UNREAD only after analysis is stored (IN-2). **No other modifying call may exist.** Fixture mode with `MAIL_SOURCE=fixtures` builds no Gmail client. `GMAIL_REAUTH` handling.
3. **Forensics (PER-1/2):** attribution order, `body_text` = the innermost original, `original_sent_at`, `week_start` and `headers_text`, all per the mail-forensics skill.
4. **Extraction (AN-6):** in a subprocess with rlimits and the 25 MB / 50 pages / 20 s limits. Keep every attachment's bytes.
5. **Rules (CONTRACT §5.2):** `normalize`, `match_keywords`, `match_areas`. Read `/config/keywords.json` and `/config/areas.json`.
6. **Analysis (CONTRACT §5.3):** the `Analysis` schema **including distress**, and an operator-context block built from `/config/people-context.json` plus the area name from `areas.json`. Two nonces, all marker families stripped from mail content, validated output with one retry, the model taken from `/config/settings.json`.
   - **Language drift (seen in tonight's smoke test):** qwen2.5 switched to Chinese partway through an answer.
     - Count it as invalid output if a `*_he` field contains any CJK characters, or if less than 60% of its letters are Hebrew. Retry once; if it fails again, mark the analysis `failed`.
     - For `qwen3*` models, send `"think": false` in the `/api/chat` request.
7. **Run output (CONTRACT §2, §4):** write `run.sqlite` exactly as in the DDL, then `mail_trigger` rows (including `distress` ≥ `distress_threshold`), `style_features = json.dumps(compute_style(body_text, original_sent_at))`, eml and attachments, then `state.json`, then `DONE` last. A failed run still writes `run_info` with `result='error'`, then `DONE`.
8. **`host/`:**
   - `setup-host.sh`: `host/bootstrap-demo.sh` already created the service user `mailsentinel` and the `$DATA` skeleton, so keep this idempotent with it. It creates the service user `mailsentinel` if missing, the `$DATA` tree with the permissions from ENV-4, the `mailnet` network with the nftables allowlist (DNS, Google OAuth and Gmail endpoints, Ollama), and recreates the Ollama container on `mailnet` (the `ollama` volume keeps the models already pulled).
   - `run-once.sh` with flock, `timeout 540` and the mounts from the kata-nerdctl skill, plus the fixture-mode switch.
   - `systemd/mailvm.service` and `mailvm.timer`.
   - `gmail-auth.py`, run once on the demo PC, which writes the token at 0600.
   - `run-now.sh`, which triggers a run by hand for the demo.

## Tests
Fast unit tests in `vm/tests/unit/`; the hook runs them after every edit, so keep them to a few seconds. Cover:
- attribution for every fixture forward type;
- `week_start` across the Saturday/Sunday boundary;
- keyword and area normalization (niqqud, tatweel, case);
- the fence and operator-context marker stripping;
- `Analysis` clamping;
- the `run.sqlite` schema matching CONTRACT §4. Load the DDL from `docs/CONTRACT.md` in the test and compare the columns.

Mock Gmail and Ollama in the unit tests. Generate fixtures with `python3 plugins/team-skills/skills/demo-mail-fixtures/generate.py fixtures/demo` (track C extends it).

## STOP: Gate 1 (PRD baseline) before the extra feature
When the core is done, and at the latest by **15:00**:
1. Stop adding features.
2. Run every check in **`docs/GATES.md`, "Gate 1: track A"**.
3. Post the **Gate 1 report** on your PR: one line per check, with ✓/✗, the command and the key output.
4. **Wait for the coordinator's "Gate 1 passed: go".** Until then, only fix ✗ items in your own folders.

## Extra feature, after the core passes
`match_areas()` is already part of the core. Once the core is done, help D by checking that area hits flow end to end on the demo PC.

## Checkpoints
- **11:00**: skeleton PR (stubs that compile and pass ruff, plus the schema test).
- **11:30–13:00 break queue:** attribution edge-case tests, extraction-limit tests, the `inject-*` fixtures through the prompt builder. Commit, but **don't push** until a person reviews at 13:00.
- **14:00, 15:00, 16:00:** push and open a PR. Before each, run `/code-review` and the `mail-security-reviewer` agent, and fix what they find.
- **16:00–17:00:** integration on the demo PC. Use the `kata-ops` agent if a run fails.
- **17:00:** first live run.
- **Freeze at 18:30.**

Ask the coordinator whenever the PRD or the contract doesn't answer something. Don't guess.
