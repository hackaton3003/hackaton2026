---
name: mail-forensics
description: Find the original sender, original send time and original text of a mail that may have been forwarded one or more times, assign it to a Sunday-to-Saturday week, and safely extract text from attachments inside the VM. Use when working on sender attribution (the "person"), the body shown and burned as THE MAIL ITSELF, week grouping for discs, or attachment parsing in vm/. Spec: docs/PRD.md sections 4, 5 (AN-6) and 8.
---

# Mail forensics

The "person" for every mail is the **original sender of the first mail in the chain** (PER-1). It drives the People screen, the burn grouping and the disc text, so attribution must be deterministic and explainable.

## Attribution order (first match wins)
Parse with `email.message_from_bytes(raw, policy=email.policy.default)`.
1. **Attached forward:** if a `message/rfc822` part exists, recurse into the innermost one (depth limit 3). Its `From`, `Date` and body are the original.
2. **Inline forward:** look for a forward separator in the first text/plain part (fall back to text/html converted to text):
   - `---------- Forwarded message ---------` (Gmail)
   - `-----Original Message-----` and `From:` / `Sent:` blocks (Outlook)
   - `Begin forwarded message:` (Apple Mail)
   - the Hebrew Gmail and Outlook variants (`הודעה שהועברה`, `ההודעה המקורית`); collect real samples and add them as found

   Parse the `From:` and `Date:`/`Sent:` lines that follow. If there are several nested forwards, take the **deepest** one.
3. **Auto-forward (server-side):** Gmail keeps the original headers, so the top-level `From` is already the original. `X-Forwarded-For` / `X-Forwarded-To` name the forwarding account; store that as `via`.
4. **Direct:** the top-level `From`.

Store:
- `person_email`: the lower-cased addr-spec, which is the person key (PER-2)
- `sender_display_name`: shown only as a hint to the operator, who sets the real name (PER-3)
- `original_date`
- `via_account`
- `attribution_method`: attached, inline, autoforward or direct

Inline forwarded headers are plain text that anyone can type. Show the method in the mail detail view. If `person_email` can't be parsed, use `unknown@invalid`.

## Original text: "THE MAIL ITSELF" (PRD 8.1)
- For forwards, use **only the innermost original message's text**. Drop the forwarder's note, the separator line and the forwarded header block.
- Prefer the text/plain part. Otherwise convert HTML to text (drop scripts, styles and hidden elements, and keep line breaks).
- Store it as `body_text`. The analysis and the disc file both use it.

## Send time and week (BRN-2)
- `original_date` comes from the innermost `Date:` (or the inline `Date:`/`Sent:` line), parsed with `email.utils.parsedate_to_datetime`. Convert it to **operator local time** (the host's timezone).
- If there's no parseable date, fall back to Gmail's `internalDate` and record `date_source = "gmail_internal"`.
- Week key: the **Sunday** on or before the local date. For example, Thursday 10/12/2026 and Friday 11/12 belong to the week of Sunday 6/12, while Sunday 13/12 starts a new week.
  ```python
  week_start = local_dt.date() - timedelta(days=(local_dt.weekday() + 1) % 7)   # Python weekday(): Mon=0 … Sun=6
  ```

## Attachments
Run attachment handling in the disposable VM, never on the host or in the app.
- **Keep every attachment's original bytes** (all types). They're burned as files (PRD 8.1).
- Record: the original filename (sanitized), the declared MIME type, the sniffed type (`python-magic`), `size` and `sha256`.
- The **burn type group** is decided by declared MIME type, falling back to the sniffed type: `image/*` is Image, `video/*` is Video, `application/pdf` is PDF, and anything else is File.
- **Text extraction for analysis (AN-6)**, with limits per attachment of 25 MB, 50 pages and a 20 s timeout (a subprocess with `resource.setrlimit`) and 200k characters per mail in total:
  - PDF with `pypdf` (text only)
  - DOCX with `python-docx`
  - XLSX with `openpyxl` (`read_only=True`, `data_only=True`)
  - TXT, CSV and HTML
  - nested .eml

  Pictures and videos aren't extracted, only counted and named. Over-limit files get the status `not_read_too_large` and are still kept and burned.
- Never execute macros, never call LibreOffice or viewers, and never follow URLs.
- Extracted text is untrusted input to the LLM; see [[mail-injection-guard]].

## Test cases to keep in fixtures
- Forwards: a Gmail inline forward (English and Hebrew), an Outlook inline forward, an attached forward, a double-nested forward, and an auto-forward with `X-Forwarded-For`
- A missing Date header
- Mails on both sides of a Saturday/Sunday boundary
- Attachments: a picture, a video, a PDF, a DOCX and an over-limit file

[[demo-mail-fixtures]] generates these.
