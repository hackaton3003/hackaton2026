# VM pipeline: data flow and budgets

Code: `main.run()` and `main.process()`. Spec: CONTRACT §2 (run dir), §4 (rows), PRD IN-1..9, IN-7 (budget).

```
run()
 ├─ load_settings / load_keywords / load_areas   (/config; bad JSON -> INTERNAL)
 ├─ load_state(/state/state.json)                (corrupt -> INTERNAL, never "first run")
 ├─ make_source(env, state).fetch()              gmail | fixtures; ids newest first, then carried-over pending
 └─ process(): for each mail, newest first
      ├─ t > 510 s ? -> pending_ids, NO rows          (carried over)
      ├─ attribute(raw, internal_date, tz)            forensics/attribution.py
      ├─ collect(raw)                                 extract/attachments.py -> worker.py subprocess
      ├─ text = subject + body + attachment text
      ├─ match_keywords / match_areas(text)           rules/match.py (code, also for pending mail)
      ├─ analysis if  elapsed + max(60, 1.5 × slowest) < 480 s  and Ollama not down
      │    analyze(mail, operator_context)  -> 'analyzed' (+ compute_style) | 'failed' | OllamaUnavailable
      ├─ write_files (eml/<id>.eml, attachments/<id>/<idx>)  then  write_mail rows  -> ONE commit
      └─ only if 'analyzed': src.mark_read(id)         (IN-2; failures only logged)
 ├─ src.next_state(done_ids, pending_ids)
 ├─ write_run_info (rollback first, always)
 ├─ state.json  (result='ok' only)
 └─ DONE        (always, last)
```

## Time budget (host kills the VM at 540 s)
| Limit | Value | Where |
|---|---|---|
| Gmail raw gets | 100 mails, 180 s | `fetch/gmail.py` `MAX_FETCH`, `FETCH_BUDGET_S` |
| Start a new analysis | `elapsed + max(60, 1.5 × slowest so far) < 480 s` | `main.ANALYZE_DEADLINE_S`, `MIN_ANALYSIS_S` |
| Write rows at all | elapsed ≤ 510 s | `main.WRITE_DEADLINE_S` |
| Extraction per mail | 60 s hard (each worker gets only the time left, ≤ 20 s), 20 worker runs, 200k chars | `extract/attachments.py` |
| Extraction at all | until 495 s; a mail cut by this is carried over with no rows (D63) | `main.EXTRACT_DEADLINE_S` |
| One worker run | 20 s wall + 20 s CPU, 768 MB AS | `extract/attachments.py` `_limits` |

## Mail outcomes
| analysis_state | Rows | seen_ids | pending_ids | UNREAD removed |
|---|---|---|---|---|
| `analyzed` | full + analysis + triggers | yes | – | yes |
| `failed` (AnalysisFailed, or the mail raised) | full, or minimal for a mail that raised | yes | – | no |
| a mail that raised **and** whose minimal row failed (D58) | none | – | yes | no |
| `pending_analysis` (over budget / Ollama down) | full, no analysis | – | yes | no |
| past 510 s or past the fetch cap | none | – | yes | no |
| extraction cut by the 495 s run deadline (D63) | none | – | yes | no |

With analyze @ 670c44d (not yet on this branch): ReadTimeout/5xx → `failed` (was `OllamaUnavailable`), and
`BudgetExhausted` (under 5 s left before `deadline`) should map to `pending_analysis`. `main.py` doesn't pass
`deadline` or catch it yet (STATUS integration items 1–2).

## Run results (`run_info`)
| result / error_code | Cause | state.json |
|---|---|---|
| `ok` | normal, incl. first run (`first_run=1`, nothing fetched) | written |
| `error` / `OLLAMA_DOWN` | `OllamaUnavailable`; the rest stay pending | not written |
| `error` / `GMAIL_REAUTH` | 401 / `invalid_grant` | not written |
| `error` / `TIMEOUT` | SIGTERM -> `RunTimeout` | not written |
| `error` / `INTERNAL` | anything else; message = exception type name only | not written |

An error run still writes `run.sqlite` + DONE, and the app ingests its rows; the host doesn't promote its
state.json (CONTRACT §2). So the next run starts from the old state: nothing is lost, but mails already analyzed
(and marked read) in the error run are fetched and analyzed again. The app upserts by `gmail_id`. A possible
second warning is open in `STATUS.md`.
