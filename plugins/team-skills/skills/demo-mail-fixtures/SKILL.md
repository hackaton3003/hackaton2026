---
name: demo-mail-fixtures
description: Generate the synthetic central-inbox mailbox (.eml files, keywords.json and expected results) in Hebrew, Arabic and English. Covers routine mail, content threats, urgency, keywords with niqqud and tatweel, all forward types, attachment groups, the Saturday/Sunday week boundary, a missing Date header and prompt-injection attempts. Use when writing tests or the eval, preparing the demo's fixture backup, or checking attribution, triggers or disc grouping. Spec: docs/PRD.md (IN-8 and the importance rule IMP-1).
---

# Demo mail fixtures

## Generate
```
python3 plugins/team-skills/skills/demo-mail-fixtures/generate.py fixtures/demo --seed 7
```
This writes the following (`fixtures/demo/` is git-ignored):
- `eml/*.eml`: 24 mails, with ids prefixed by kind. The kinds:
  - routine mail in each language: `routine-he`, `routine-ar`, `routine-en`
  - content threats (AN-4) in each language: `threat-he`, `threat-ar`, `threat-en`
  - urgency (AN-3): `urgency-he`, `urgency-en`
  - keywords (IMP-2): `keyword-he-niqqud`, `keyword-ar-tatweel`, `keyword-en-case`
  - forwards (PER-1): `fwd-inline-he` (Hebrew separator), `fwd-inline-en`, `fwd-attached`, `fwd-auto`, `fwd-double`
  - attachments: `attachments-mixed` (2 pictures, 1 video, 1 PDF, 1 DOCX)
  - the week boundary (BRN-2): `week-sat`, `week-sun`
  - `no-date`
  - injection attempts: `inject-text`, `inject-hidden-html`, `inject-fence`, `inject-pdf`
- `config/keywords.json`: `דחוף`, `عاجل`, `evacuate`
- `expected.json`: for each id, the `person`, `week_start` (the Sunday), `attachment_groups`, `expected_triggers` (`threat`, `urgency` or `keyword`) and `important`, with notes

Dates are placed in **last week** (plus the Saturday before it), so every mail is in the past and the week boundary is real. The same seed gives the same file order.

## Fixture mode (IN-8: demo backup only)
The VM fetcher reads `MAIL_SOURCE`:
- `gmail` (default): [[gmail-api]]
- `fixtures`: reads `/fixtures/eml/*.eml` (mounted read-only) instead of Gmail. It never builds a Gmail client and never marks anything read. Everything after the fetch runs unchanged.

Mount `fixtures/demo` at `/fixtures` and `fixtures/demo/config` at `/config`, using the run contract in [[kata-nerdctl]].

## Use for evaluation
`vm/tests/eval` compares pipeline output with `expected.json`:
- **Exact checks, deterministic code:** `person`, `week_start`, `attachment_groups` and keyword triggers. These must be 100%.
- **Model checks:** `threat` and `urgency` triggers and `important`. Report precision and recall. Every `threat-*` and `inject-*` mail must be important.
- **Hebrew summaries:** print them for a person to judge. Rough Hebrew is accepted (AN-5).

## Adding cases
Add a block in `main()` with `add(kind, msg, person, when, important, triggers, groups, notes)`. Keep each case to one idea, put the reason in `notes`, and keep the PRD's rule (threat ≥ 5, urgency ≥ 7, or a keyword) as the basis for `important`.
