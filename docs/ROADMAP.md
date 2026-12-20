# Mail Sentinel: Roadmap

Status: drafted 2026-12-20. Team: 3 coders. Time left until the demo: **9 hours**.

`docs/PRD.md` is Stage 1 and is still the source of truth. Stretch features are specified as **proposals** in PRD §12 and need product-owner (PO) approval before anyone builds them. Times are hours from kickoff (H0).

## Stage 1: PRD baseline (H0:00–6:00, must ship)

`vm/`, `host/` and `desktop/` don't exist yet, so Stage 1 is most of the available time. There are three parallel tracks, one per coder.

| Track | Scope (PRD IDs) | Skills |
|---|---|---|
| **A: VM + host** | Kata VM, `run-once.sh`, systemd timer, lock and timeout (IN-3), `mailnet` allowlist (§9), Ollama container (ENV-5), Gmail sync and mark-read (IN-1/2/4/5/7/9), raw storage (IN-6), fixture mode (IN-8), attribution (PER-1/2), attachment extraction (AN-6), analysis (AN-1..5, AN-7), keyword hits (IMP-2/3) | kata-nerdctl, gmail-api, mail-forensics, local-llm-agent, mail-injection-guard |
| **B: Desktop app** | Run ingest (APP-5), Inbox and mail detail (APP-1), Important view with banner, notification and repeating sound (IMP-4..7, APP-2), naming people (PER-3/4), Rules and Settings (APP-4) | tauri-desktop, ui-ux-pro-max |
| **C: Burn, data, eval** | Disc text file and attachment names (§8.1), ISO, burn and verify (BRN-1..9), People + Burn flow (APP-3, with B), demo fixtures, model evaluation (AN-1), demo machine setup (§11) | optical-burn, demo-mail-fixtures, local-llm-agent |

### Milestones
| When | What |
|---|---|
| H0:00–0:30 | Split the work into tasks (`superpowers:writing-plans`). **Freeze the `run.sqlite` schema** (§9), the only shared interface between tracks A and B. Generate the fixtures. Ask the PO open question 1 below. |
| H0:30–4:30 | Build in parallel, with unit tests (fixture-driven, run anywhere). |
| H4:30–5:30 | Integrate on the demo machine in fixture mode, end to end. |
| H5:30–6:00 | Do a live Gmail run, burn a test disc, and open the disc on a Windows PC. |
| **H6:00 gate** | Stretch work starts **only if** demo steps 1–4 (PRD §1) pass in fixture mode **and** with live Gmail. Otherwise everyone keeps working on Stage 1. |

## Stage 2: stretch features (H6:00–7:30, if the gate passes)

Ordered by value per hour. Build one feature at a time, and drop anything that isn't done by the freeze.

### 1. PUSH: phone alert (~30–45 min, app only), PRD PUSH-1..4
- When IMP-4 fires, the desktop app POSTs to `https://ntfy.sh/<random secret topic>`. The message is fixed Hebrew text with **counts only**, for example "Mail Sentinel: 2 new important mails". No names, subjects, summaries or scores leave the machine.
- The topic is generated and stored in Settings and shown as a QR code for the phone's ntfy app. The request is sent from Rust (reqwest) and the only allowed host is `ntfy.sh`. The VM never sends a push.
- One push goes out per run that brings new important mail. Settings has a "test push" button.
- A failed push shows in run status and never blocks the banner or the sound.

### 2. AREA: threat by area, list view (~1.5 h), PRD AREA-1..5
- In the Rules screen the operator manages **areas**: a name plus aliases in Hebrew, English and Arabic.
- **v1 is deterministic, with no model change.** Aliases match like keywords: the IMP-2 normalizer (niqqud, harakat, tatweel) runs over subject, body and attachment text. Matching runs in the VM next to the keyword hits, and the app stores the result as `area_hit(mail, area)`.
- An area's level is the **max threat** of the mails mentioning it within a window (default 24 h, set in Settings), shown with the number of mails and of distinct people.
- The view is a sorted Hebrew list with colour bands (0–4, 5–7, 8–10). Clicking an area lists its mails.

### 3. INC: incident correlation (~1 h, needs AREA), PRD INC-1..3
- This is deterministic and runs in the app. Mails with threat ≥ 5 from **at least 2 different people** that hit the same area within a time window form one **incident**.
- The Important view shows an incident card with the people, the time span, the max threat, and the member mails' existing Hebrew summaries.
- No new LLM call is added in Stage 2.

**Feature freeze at H7:30.**

## Hardening and demo (H7:30–9:00)
- Run `mail-security-reviewer` on every changed folder, `eval-runner` if analysis changed, `ui-reviewer` on the screens, and `/code-review`.
- Walk through the PRD §11 checklist and re-authorize Gmail.
- Do a final Windows check of the test disc.
- Rehearse the demo twice, including the switch to fixture mode.
- If PUSH shipped: subscribe the demo phone to the topic and show the alert during demo step 1.

## Stage 3: after the hackathon

### STY: writing-pattern and distress agent, PRD STY-1..5
The goal is to flag when a person writes very differently from their usual style, or seems to be writing under distress or duress. It shows signals and is **not** a personality profile.
- **Style features, computed in code inside the VM:** length, sentence length, language mix, punctuation and emoji rate, greeting and sign-off, send hour, reply latency.
- **Distress score:** the model adds `distress` (0–10) with a Hebrew reason. It's one more schema field under the same §6.1 fencing, and has to pass `mail-injection-guard` and eval (with the false-positive rate measured).
- **Baseline comparison, in the app:** each mail is compared with that person's history. Until the person has at least N earlier mails, the app shows "no baseline yet". Otherwise it shows a "writing pattern change" tag that lists the specific signals that changed.
- **Demo data:** the fixtures must give people earlier history so the demo can show a baseline.

### Other Stage 3 items
- **AREA v2:** the LLM returns `places[]`, which catches places that have no alias. Add an offline map (bundled GeoJSON, no online tiles or geocoding).
- **INC v2:** a combined Hebrew incident brief, produced by the LLM **inside the VM** under §6.1.

## Open questions for the PO
The answers go into PRD §12.
1. **(Decide at H0.)** May the Stage 1 analysis schema reserve `distress` and `places[]` now, so the prompt and the evaluation are done only once?
2. Does an area threat, an incident or a writing-pattern change make a mail **important** (IMP-1), so it triggers the sound and the push? Or is it display-only?
3. Is a content-free push through the public ntfy.sh server acceptable under AN-1 and the "no remote access" non-goal?
4. What should the windows and thresholds be: the area window (24 h?), the incident window and minimum number of people (2?), and the minimum number of mails for a STY baseline?
5. For STY, is this framing approved: the operator only sees signals, no "profile" score is ever stored, and the tag wording is agreed?
