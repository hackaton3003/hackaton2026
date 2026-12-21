# vm/ — Mail Sentinel VM pipeline (track A)

Python 3.12 that runs once per 10 min inside an ephemeral Kata VM (image `mailvm`), entry `python -m main`.
It reads mail (Gmail or fixtures), attributes it, extracts attachment text, matches rules, asks Ollama
and writes one run dir for the desktop app.
Spec: `docs/PRD.md` (wins), interfaces: `docs/CONTRACT.md` §2 run dir, §3 config, §4 `run.sqlite`, §5 Python APIs.
Track A has two sessions: **flow 1** = pipeline (fetch, forensics, extract, runout, main), **flow 2** = rules, analyze, host/.

## Read next
- `vm/docs/STATUS.md` (flow 1) and `vm/docs/STATUS-flow2.md` (flow 2, once it exists): branches, PRs, reviews, open items, dated. **Read first.**
- `vm/docs/PIPELINE.md`: data flow, time budgets, mail outcomes, run results
- `vm/docs/DECISIONS.md`: choices the PRD doesn't spell out (attribution, limits, Gmail, failures, keywords, prompt, LLM errors, host firewall)

## Module map
| Path | What | Owner |
|---|---|---|
| `main.py` | `run()`: config, state, source, `process()` per mail, run_info, state.json, DONE | flow 1 |
| `fetch/source.py` | `MailSource` protocol, `load_state` (strict), `merged_state`, `make_source` | flow 1 |
| `fetch/gmail.py` | Gmail incremental sync, rate limit, retry, `mark_read` (the ONLY modifying call) | flow 1 |
| `fetch/fixtures.py` | Fixture mode (IN-8): `<dir>/eml/*.eml`, no Google import | flow 1 |
| `forensics/model.py` | Shared dataclasses `Attribution`, `AttachmentInfo`, `MailForAnalysis` | **both flows: ask before changing a field** |
| `forensics/attribution.py` | `attribute()`: original sender, send time, week, body (PER-1/2, BRN-2) | flow 1 |
| `forensics/htmltext.py` | HTML to text, hidden content dropped, linear time | flow 1 |
| `extract/attachments.py` | `collect()`: attachments in MIME order, names, type groups, sandboxed extraction | flow 1 |
| `extract/worker.py` | Extraction subprocess (PDF/DOCX/XLSX/text/HTML/eml), run under rlimits only | flow 1 |
| `runout/schema.py` | `run.sqlite` DDL, verbatim CONTRACT §4 (a test diffs it) | flow 1 |
| `runout/writer.py` | Rows, triggers (IMP-1/1b), eml + attachment files, state.json, DONE | flow 1 |
| `rules/match.py` | `normalize`, keyword and area matching in code, config loaders (IMP-2/3, AREA-2) | flow 2 |
| `analyze/config.py` | `Settings(model, distress_threshold)`, `load_operator_context` (PROF-1..3) | flow 2 |
| `analyze/prompt.py` | `build_messages`, `clean_mail_text`: nonce fences, marker stripping, byte budget | flow 2 |
| `analyze/llm.py` | `analyze()`: Ollama `/api/chat`, validate/clamp, Hebrew drift, retry, error classes | flow 2 |
| `sty/features.py` | `compute_style()` (STY-1); a stub on the track A stack, the real one on origin/main | track D |

**Version skew:** `rules/` and `analyze/` on `track-a-runout` come from a local merge of c18ff67. The current flow 2
code is `track-a-analyze` @ 670c44d (adds `deadline`, `BudgetExhausted`, new error classes). See STATUS.md.

## Commands (run from `vm/`)
- Tests: `/usr/bin/python3 -m pytest -q` (system Python with the user-site deps; under 10 s). `vm/.venv` lacks `httpx`, and an activated venv makes plain `python3` that broken one: use the full path.
- Lint: `ruff check .` (line length 120, rules E F W I B UP S).
- Deps: edit `requirements.in`, then rebuild the hash lock `requirements.txt` with the command at the top of `requirements.in` (it runs inside the pinned base image). Never hand-edit `requirements.txt`.
- Gate 1 IN-2 grep: `grep -rnE "\.(trash|delete|batchDelete|send|insert|import_)\(|drafts\(|labels\(\)" vm/ --exclude-dir=.venv`, which must find nothing.
- Fixtures: the tests use `fixtures/demo` if present, else generate one (`tests/unit/conftest.py`). Ollama is mocked with `httpx.MockTransport`.
- Keep `tests/unit` under 10 s (5.8 s on 2026-12-21 after D115; it had crept to 9.2 s): the post-edit hook runs it after every Python edit. Slow tests
  (worker timeout, DOCX/XLSX, two-run pipeline tests, hostile-input bounds) live in `tests/eval/test_slow_*.py`:
  `/usr/bin/python3 -m pytest -q tests/eval`. Shared fixtures (`demo_dir`, `expected`) are in `tests/conftest.py`.

## Invariants (never break)
1. **IN-2:** the only Gmail write is `mark_read` (remove `UNREAD`), and only after the mail's rows are committed with `analysis_state='analyzed'`. Never on pending or failed mail, never in fixture mode. No Gmail calls in `rules/` or `analyze/`.
2. **DONE is the last write** of every run, error runs included. state.json is written only for `result='ok'`.
3. **Mail content is hostile:** every parser is bounded (size, depth, part count, time), and `attribute()` / `collect()` are built not to raise on bad input (`process()` still catches anything that does). Attachments are parsed only in `extract/worker.py` under rlimits.
4. **The LLM gets no tools**, one mail per call, schema-only output (`format` = `Analysis` schema), and the reply is validated and clamped. The prompt never contains `headers_text`, `display_name_hint`, the sender address or Gmail labels (AN-7, PER-3).
5. **Fences:** the OPERATOR_CONTEXT block comes first and is left out when empty, and it and EMAIL_CONTENT get separate random nonces. Everything that goes into the prompt passes `clean_mail_text` (all 4 marker families stripped, `<<<`/`>>>` runs shortened) (PROF-3, CONTRACT §5.3).
6. **Rules are code:** keyword and area hits and triggers (`runout/writer.triggers()`) are computed in code and stored independently of the analysis, so the model can't cancel them (IMP-3, AREA-2).
7. **Config:** a missing file means empty/defaults; a broken file fails the run (`INTERNAL`), never a silent "no rules".
8. **Logs never carry mail text:** only `log(what, exc, gmail_id)`, which prints the exception type and id.
9. **Schema is frozen:** `runout/schema.py` equals CONTRACT §4. Change the CONTRACT first, through the coordinator.
10. **One mail never sinks a run:** a mail that raises gets a minimal `failed` row and goes to `seen_ids`. **`RunTimeout` is a `BaseException`**, so no `except Exception` can swallow the host's SIGTERM.

## Keep the docs current (every session, as you go)
- **Same commit as the code:** a change to behaviour, a limit, an interface or an error mapping updates `vm/docs` in that commit (a D-entry in DECISIONS.md, the item in your STATUS file). No "docs later".
- **After each task:** update your STATUS file (date + time, branch tips, test count, open items).
- **Ownership, so merges don't conflict:** flow 1 owns this file, `STATUS.md`, `PIPELINE.md` and the DECISIONS sections Attribution → Ownership. Flow 2 owns `STATUS-flow2.md` and the DECISIONS sections Rules, Analysis, Host. Edit only your own.
- **D-numbers:** flow 1 uses D51–D99, flow 2 uses D100+. Never rewrite an entry: mark it "superseded by Dn".
- Check each doc claim against the code; cite PRD/CONTRACT IDs and `file:function`, never copy spec text.

## Conventions
- Cite PRD/CONTRACT IDs in docstrings and commits (`vm: ... (IN-7)`). Commit messages carry the detail; read `git log` for history.
- Tests double as specs: `tests/unit/test_<module>.py`; the Gate 1 test is `test_pipeline.py::test_gate1_all_fixtures`.
- Env with defaults: `OUT_DIR=/out`, `CONFIG_DIR=/config`, `STATE_FILE=/state/state.json`, `GMAIL_TOKEN`, `FIXTURES_DIR`, `MAIL_SOURCE`, `RUN_ID`, `TZ`, `OLLAMA_URL` (default `http://ollama:11434`).
