# vm/ — Mail Sentinel VM pipeline (track A)

Python 3.12 that runs once per 10 min inside an ephemeral Kata VM (image `mailvm`), entry `python -m main`.
It reads mail (Gmail or fixtures), attributes it, extracts attachment text, matches rules, asks Ollama
and writes one run dir for the desktop app.
Spec: `docs/PRD.md` (wins), interfaces: `docs/CONTRACT.md` §2 run dir, §3 config, §4 `run.sqlite`, §5 Python APIs.

## Read next
- `vm/docs/PIPELINE.md`: data flow, time budgets, run results, which files a run writes
- `vm/docs/DECISIONS.md`: choices the PRD doesn't spell out (attribution, dates, limits, Gmail sync, failure handling)
- `vm/docs/STATUS.md`: branch stack, PRs, reviews, open items (dated; update it each session)

## Module map
| Path | What | Owner |
|---|---|---|
| `main.py` | `run()`: config, state, source, `process()` per mail, run_info, state.json, DONE | A flow 1 |
| `fetch/source.py` | `MailSource` protocol, `load_state` (strict), `merged_state`, `make_source` | A flow 1 |
| `fetch/gmail.py` | Gmail incremental sync, rate limit, retry, `mark_read` (the ONLY modifying call) | A flow 1 |
| `fetch/fixtures.py` | Fixture mode (IN-8): `<dir>/eml/*.eml`, no Google import | A flow 1 |
| `forensics/model.py` | Shared dataclasses `Attribution`, `AttachmentInfo`, `MailForAnalysis` | **shared with flow 2: ask before changing a field** |
| `forensics/attribution.py` | `attribute()`: original sender, send time, week, body (PER-1/2, BRN-2) | A flow 1 |
| `forensics/htmltext.py` | HTML to text, hidden content dropped, linear time | A flow 1 |
| `extract/attachments.py` | `collect()`: attachments in MIME order, names, type groups, sandboxed extraction | A flow 1 |
| `extract/worker.py` | Extraction subprocess (PDF/DOCX/XLSX/text/HTML/eml), run under rlimits only | A flow 1 |
| `runout/schema.py` | `run.sqlite` DDL, verbatim CONTRACT §4 (a test diffs it) | A flow 1 |
| `runout/writer.py` | Rows, triggers (IMP-1/1b), eml + attachment files, state.json, DONE | A flow 1 |
| `rules/match.py` | Keyword and area matching in code (IMP-2, AREA-2) | A flow 2 |
| `analyze/` | Prompt fencing, Ollama call, validation (CONTRACT §5.3) | A flow 2 |
| `sty/features.py` | `compute_style()` (STY-1); stub here, real one on origin/main | track D |

## Commands (run from `vm/`)
- Tests: `python3 -m pytest -q` (system python3 with the user-site deps; ~6 s, 257 pass + 1 skip). `vm/.venv` lacks `httpx`: don't use it.
- Lint: `ruff check .` (line length 120, rules E F W I B UP S).
- Gate 1 IN-2 grep: `grep -rnE "\.(trash|delete|batchDelete|send|insert|import_)\(|drafts\(|labels\(\)" vm/ --exclude-dir=.venv`, which must find nothing.
- Fixtures: the tests use `fixtures/demo` if present, else generate one (`tests/unit/conftest.py`).
- Keep `tests/unit` under 10 s: the post-edit hook runs it after every Python edit.

## Invariants (never break)
1. **IN-2:** the only Gmail write is `mark_read` (remove `UNREAD`), and only after the mail's rows are committed with `analysis_state='analyzed'`. Never on pending or failed mail, never in fixture mode.
2. **DONE is the last write** of every run, error runs included. state.json is written only for `result='ok'`.
3. **Mail content is hostile:** every parser is bounded (size, depth, part count, time), and `attribute()` / `collect()` are built not to raise on bad input (`process()` still catches anything that does). Attachments are parsed only in `extract/worker.py` under rlimits.
4. **Logs never carry mail text:** only `log(what, exc, gmail_id)`, which prints the exception type and id.
5. **Rules are code:** keywords and areas are matched in code, triggers are computed in `runout/writer.triggers()`, and the model can't override them.
6. **Schema is frozen:** `runout/schema.py` equals CONTRACT §4. Change the CONTRACT first, through the coordinator.
7. **One mail never sinks a run:** a mail that raises gets a minimal `failed` row and goes to `seen_ids`, so it is never retried forever.
8. **`RunTimeout` is a `BaseException`**, so no `except Exception` can swallow the host's SIGTERM.

## Conventions
- Cite PRD/CONTRACT IDs in docstrings and commits (`vm: ... (IN-7)`). Commit messages carry the detail; read `git log` for history.
- Tests double as specs: `tests/unit/test_<module>.py`; the Gate 1 test is `test_pipeline.py::test_gate1_all_fixtures`.
- Paths come from env with defaults: `OUT_DIR=/out`, `CONFIG_DIR=/config`, `STATE_FILE=/state/state.json`, `GMAIL_TOKEN`, `FIXTURES_DIR`, `MAIL_SOURCE`, `RUN_ID`, `TZ`, `OLLAMA_URL` (default `http://ollama:11434`).
