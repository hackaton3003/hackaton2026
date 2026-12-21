# VM decisions (not spelled out in the PRD)

One entry per decision: **decision**, *why*, where in code, the test. Spec IDs point to `docs/PRD.md` / `docs/CONTRACT.md`.
Add new entries at the end of their section; don't rewrite history. Mark a replaced entry "superseded by Dn".

## Attribution (PER-1/2, BRN-2): `forensics/attribution.py`
- **D1. Method order: attached > inline > autoforward > direct.** Attached = innermost `message/rfc822`, depth ≤ 3. Inline = the **deepest** separator whose header block has a parseable From (Gmail/Outlook/Apple; From/Date labels in en/he/ar). Autoforward = `X-Forwarded-For` / `X-Forwarded-To`. *Why:* the original author is what gets burned; the deepest forward is the original. `attribute()`, `_inline_forward()`, `_attached_original()`. Tests: `test_attribution.py` (each `fwd-*` fixture, Outlook/Apple/Hebrew, depth limit).
- **D2. `via_account`** = top From for attached/inline, first `X-Forwarded-For` token for autoforward, `None` for direct. **`subject`** = the top-level (inbox) subject, whitespace-collapsed.
- **D3. An attached original with an inline forward inside** uses the inline sender, but its own `Date` if the inline date doesn't parse.
- **D4. Send-time chain:** original Date (`header`) → Gmail internalDate (`gmail_internal`) → topmost parseable `Received` (`gmail_internal`; the fixture stand-in for internalDate) → top `Date` (`header`) → now (`gmail_internal`). `_send_time()`.
- **D5. Forward-date zones:** a trailing `GMT+2` / `UTC-05:00` / `+0200` is the offset; a zone-less forward date is **operator-local, not UTC**; a naive `parsedate` result counts as UTC only for `-0000`. *Why:* forwarders show local time; guessing UTC moved Sat/Sun mails into the wrong week. `parse_date()`.
- **D6. Operator zone** = `ZoneInfo($TZ)` (the `tzdata` wheel is in `requirements.txt`, so it works without system zoneinfo). A TZ that doesn't resolve logs a warning and uses the process zone. `main.operator_tz()`. Test: `test_bad_tz_warns`, `test_operator_tz`.
- **D7. `headers_text`** = the raw top header block, folding kept, lines CRLF-joined. **`body_text`** is capped at 1M chars and header values at 4k. `headers_text()`, `MAX_BODY`, `MAX_HEADER`.

## Hostile input
- **D8. HTML to text** drops script/style/head and hidden content: `display:none`, `visibility:hidden`, `hidden`, zero font-size/opacity/height/width (any unit), off-screen positioning, white-on-white (not on dark backgrounds), and `<style>` class/id rules. HTML5 implied end tags, so an unclosed hidden `<p>` doesn't hide what follows. Linear time: counters, look-back ≤ 64, stack ≤ 1000. *Why:* hidden text is an injection channel (mail-injection-guard). `forensics/htmltext.py`.
- **D9. MIME bounds:** an iterative walk (depth 20, 1000 parts). A MIME bomb that makes the stdlib parser raise `RecursionError` falls back to headers + raw body. `parse_message()`, `iter_parts()`.
- **D10. Inline-forward scan** looks at the last 200 separators and at most 40 header lines after each one.

## Attachments (AN-6, PRD §8.1): `extract/attachments.py`, `extract/worker.py`
- **D11. What counts as a file:** every non-multipart leaf in MIME order, except `text/plain`/`text/html` body parts with no filename or attachment disposition. The `message/rfc822` forward part itself is **not** a file, but its inner attachments are. Other text parts (calendar, vcard) **are** files. `_is_attachment()`.
- **D12. Names:** base name only; drops Cc/Cf/Cs/Co/Cn/Zl/Zp (incl. bidi), `/ \ : * ? " < > |` → `_`, leading/trailing ` .-` stripped, ≤ 200 chars and 240 UTF-8 bytes, fallback `attachment<idx><ext>`. `sanitize_name()`.
- **D13. `type_group`** by declared MIME; the sniffed MIME (libmagic, else a signature table) only when declared is missing or `application/octet-stream`. `type_group()`.
- **D14. Sandbox:** `worker.py` runs as `python -E -P` with a minimal env and rlimits AS 768 MB, CPU 20 s, FSIZE 0, CORE 0, NOFILE 64, plus a 20 s wall timeout. *Why `-E -P` and not `-I`:* `-I` also drops the user site, where the dev PC keeps the deps. `run_worker()`.
- **D15. Limits:** 25 MB and 50 pages per attachment (DOCX without `<Pages>`: 500 words per page; XLSX: 2500 rows). Per mail: 200k chars, 60 s, 20 worker runs. Broken PDFs fall back to a raw `Tj`/`TJ` scan (the `inject-pdf` fixture has no xref).
- **D16. Status mapping:** timeout, CPU kill (rc -9/-24), MemoryError or over a limit → `not_read_too_large`. Truncated → `not_read_too_large` **with** the partial text still sent to the analysis. Bad output or a parse failure → `error`. Image/video/macro/unknown → `not_read_type`. The bytes are always kept. Untrusted charset values are validated before they reach argv.

## Gmail sync (IN-1..9): `fetch/gmail.py`, `fetch/source.py`
- **D17. First run** stores `getProfile.historyId` **and** `last_internal_date = now`, and fetches nothing. *Why:* a later 404 fallback must never backfill old mail (IN-4).
- **D18. history.list 404:** call `getProfile` **first** (so nothing arriving during the listing is lost), then `messages.list q="in:inbox after:<last_internal_date>"`. If `last_internal_date` is 0, skip the listing.
- **D19. Caps:** at most 100 raw gets and 180 s per run; ids over that go to `pending_ids` without rows. `seen_ids` keeps the newest 5000.
- **D20. Rate and errors:** limiter at 5000 units/min (Gmail allows 6000); 429/5xx are retried 4× with exponential backoff + jitter; 401/`invalid_grant` → `GmailReauthError` → `GMAIL_REAUTH`. A 404 on `messages.get` skips the id.
- **D21. Corrupt state.json fails the run (`INTERNAL`)**; it is never treated as a first run. *Why:* a silent first run would skip mail. `load_state()`. Test: `test_corrupt_state_is_internal_error_not_first_run`.
- **D22. Fixture mode** never imports the Google libs, never marks read, skips stems already in `seen_ids`, passes `history_id`/`last_internal_date` through unchanged, and never counts as a first run. `fetch/fixtures.py`.

## Pipeline: `main.py`, `runout/writer.py`
- **D23. Budget:** newest first; start an analysis only if `elapsed + max(60, 1.5 × slowest) < 480 s`; past 510 s, carry over without rows (the host kills at 540 s). See `PIPELINE.md`.
- **D24. Order per mail:** files, then all rows in one commit, and only then `mark_read` (IN-2). A failing `mark_read` is only logged (the mail stays UNREAD).
- **D25. Keyword and area hits are written for pending mail too**, so a keyword warning doesn't wait for Ollama.
- **D26. `failed` analysis** → `seen_ids`, **not** marked read, so it stays visible as unread in Gmail and is never retried.
- **D27. `OllamaUnavailable`** → run error `OLLAMA_DOWN`; this mail and the rest are stored as `pending_analysis`.
- **D28. A mail that raises** (poison mail) gets a minimal `failed` row: raw eml, From found by regex, body ≤ 200k chars, keyword hits (no areas, no attachments), `date_source='gmail_internal'`. It goes to `seen_ids`. `write_minimal()`. Tests: `test_poison_mail_*`.
- **D29. `RunTimeout(BaseException)`** is raised from the SIGTERM handler. Test: `test_run_timeout_is_not_swallowed`.
- **D30. Logs** = `mailvm: <what> id=<gmail_id> (<ExceptionType>)`, never messages or frames; `error_message` for INTERNAL is the type name only. Test: `test_run_failure_log_has_no_mail_text`.
- **D31. Triggers in code:** threat ≥ 5, urgency ≥ 7, one per keyword, distress ≥ `settings.distress_threshold` (default 6). `triggers()`. Style flags (IMP-1b) are added by the app (track D), not here.
- **D32. File ids** must match `^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$` with no `..`; files are written to a tmp file and then `os.replace`d. `safe_id()`, `_write()`.

## Ownership
- **D33.** `forensics/model.py` dataclasses are shared with flow 2 (`analyze/`). Ask before changing any field. `rules/` and `analyze/` belong to flow 2, and `sty/` to track D.
