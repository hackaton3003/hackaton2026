# Mail Sentinel: Product Requirements

Status: agreed with the product owner on 2026-12-17. This is the single source of truth: if code, skills or CLAUDE.md disagree with it, this document wins. **Anything not written here is undecided, so ask instead of assuming.**

## 1. Goal
Several accounts forward mail into one central Gmail inbox. Every 10 minutes, Mail Sentinel fetches new mail inside a throwaway Kata VM. A local AI model then summarizes each mail in Hebrew and scores how urgent it is and whether it describes a threat. The operator is warned about important mail in a Hebrew desktop app, and can burn each sender's mail to DVD, one person and one week per disc.

### Demo (hackathon)
On the demo machine, the team sends test mails to the forwarding accounts live. Within one cycle (at most 10 minutes; the timer can be triggered by hand), the mails appear in the app with Hebrew summaries:
1. A mail describing a danger triggers the warning banner, the notification and the repeating sound.
2. The operator marks it handled.
3. The operator names the sender, picks a week, and burns and verifies a DVD.
4. The disc is opened on a Windows PC.

If the network fails, the same flow runs on the generated test mails (fixture mode).

### Non-goals
- No sending schedules, time windows or frequency checks.
- No classification or categories.
- No cyber-threat scoring for the operator (phishing, malware). Protection against hostile mail still exists, but only inside the system (§6.1).
- No login, no multi-user setup and no remote access.
- No dev mode. Everything is tested on the demo machine.
- No OCR or video analysis.
- No backfill of mail that existed before the first run.
- No interface languages other than Hebrew.

## 2. Environment
| ID | Requirement |
|---|---|
| ENV-1 | One machine runs everything: **Ubuntu 24.04**, **NVIDIA RTX 4060 (8 GB)**, DVD±R burner, KVM. |
| ENV-2 | Code is written on a development machine (Ubuntu 26.04, no GPU or burner) and tested only on the demo machine. |
| ENV-3 | Kata Containers runs through **containerd + nerdctl** (runtime `io.containerd.kata.v2`). |
| ENV-4 | All data lives under **`/var/lib/mail-sentinel`** (`$DATA`), owned by a dedicated service user; the operator's account can read it and write the app's own files. |
| ENV-5 | Ollama runs in a runc container on the host with the GPU, reachable from the VM only over the `mailnet` network. |

## 3. Mail intake
| ID | Requirement |
|---|---|
| IN-1 | Read the single central Gmail inbox through the **Gmail API** with an OAuth Desktop-app client, using the **`gmail.modify` scope**. |
| IN-2 | `gmail.modify` is used **only** to remove the `UNREAD` label from a mail once it has been fetched **and** analyzed. No other modifying call (trash, delete, labels, send, drafts) may exist in the code. |
| IN-3 | A systemd timer starts one run **every 10 minutes**. Each run is a **new Kata VM**, which is destroyed afterwards. Runs never overlap (lock), and a run is stopped after **9 minutes**. The VM gets **2 GB RAM and 2 CPUs**. |
| IN-4 | The **first run records Gmail's current history ID and fetches nothing**; only mail that arrives afterwards is processed. Later runs use `history.list` incrementally. If the history ID is too old (404), the run fetches inbox mail newer than the last processed mail's time and skips ids it has already seen. |
| IN-5 | New mail is detected through the history API, not the UNREAD state, so mail opened in Gmail on the web isn't missed. |
| IN-6 | Each mail is stored as its original raw bytes (`.eml`) plus its attachments, **forever** (no automatic deletion). |
| IN-7 | If more mail arrives than one run can analyze, it's analyzed **newest first**. The rest stays `pending_analysis` (visible in the app, still UNREAD in Gmail) and is analyzed in the next run. |
| IN-8 | **Fixture mode** (`MAIL_SOURCE=fixtures`) reads generated `.eml` files instead of Gmail, never calls Gmail and never marks anything read. It's used only as the demo backup. |
| IN-9 | The OAuth app runs in Testing status, so the refresh token expires after **7 days**. When that happens, the run fails with a clear "re-authorize Gmail" error, which the app shows. |

## 4. Person (sender identity)
| ID | Requirement |
|---|---|
| PER-1 | A mail's person is the **original sender of the first mail**: the top-level From for direct and auto-forwarded mail, or the innermost sender of an attached or inline forward. |
| PER-2 | A person is identified by their lower-cased email address. |
| PER-3 | **The operator names each person** in the app. Until named, the person is shown by email address with a "needs a name" badge, and **burning is blocked** for them. |
| PER-4 | The name the operator sets is used everywhere: the app, the disc text and the attachment file names. |

## 5. Analysis
| ID | Requirement |
|---|---|
| AN-1 | A local LLM through Ollama on the RTX 4060: a 7–8B model at Q4 quantization with `num_ctx` 8192. Which model is decided by evaluation on the test mails (Hebrew output quality is the deciding factor). No mail content leaves the machine. |
| AN-2 | Each mail gets: a **summary in Hebrew**, an **urgency** score from 0 to 10 with a Hebrew reason, and a **threat** score from 0 to 10 with a Hebrew reason. |
| AN-3 | **Urgency** means time pressure (deadlines, "now", "today") and requests for action. |
| AN-4 | **Threat** means a danger or threat **described in the mail's content**, such as warnings like "be careful" or "an attack is expected", or mentions of harm or emergency. It does **not** mean phishing or malware detection. |
| AN-5 | Mail can be in **English, Hebrew or Arabic**. Output is always Hebrew, and somewhat rough Hebrew is accepted. |
| AN-6 | Attachment text (PDF, DOCX, XLSX, TXT, CSV, HTML, nested mail) is extracted inside the VM and included in the analysis. The limits are 25 MB and 50 pages per attachment; larger attachments are kept and burned but not read. Pictures and videos are only **counted and named** for the model. |
| AN-7 | Gmail's own labels (IMPORTANT, STARRED, categories) are **ignored**. |

## 6. Importance and warnings
| ID | Requirement |
|---|---|
| IMP-1 | A mail is **important** if **any** of these is true: threat ≥ **5**, urgency ≥ **7**, or a **keyword rule** matches. |
| IMP-2 | Keywords are managed in the app's Rules screen. A keyword matches as a **case-insensitive substring** over the **subject, body and attachment text**. Hebrew niqqud, Arabic harakat and tatweel are **ignored** on both sides. |
| IMP-3 | A rule match is computed in code. The model can't cancel it, and the model's scores can't be lowered by content in the mail (§6.1). |
| IMP-4 | When a run brings new important mail, the app shows a **banner**, sends a **desktop notification** and plays a **sound**. |
| IMP-5 | The sound **repeats** at an interval the operator sets until every new important mail is **marked handled**. |
| IMP-6 | Each important mail shows **which triggers fired**, as tags such as "threat 8/10", "urgency 7/10" or "keyword: X", each with its reason. |
| IMP-7 | The **Important view** lists all important mail. Handled mail stays in the list with a "handled" tag. |

### 6.1 Protection from hostile mail (internal, no operator warning)
- All mail content is untrusted. The model has no tools, analyzes one mail per call, gets its content inside random-nonce fences, and must return schema-only output that's validated and clamped.
- Attachments are parsed only inside the VM, with limits in a subprocess. Macros never run, and no viewers are used.
- The app never renders raw mail HTML and never opens attachments.

## 7. Desktop app
Tauri 2 + React + Tailwind + shadcn/ui, Linux only, **Hebrew-only interface, right to left**, no login. Mail content displays correctly in English, Hebrew and Arabic (each text block's direction is detected automatically).

| ID | Screen | Acceptance criteria |
|---|---|---|
| APP-1 | **Inbox + mail detail** | Lists all mail, newest first, showing the person's name (or email), subject, date, the summary's first line, important tags and a burned badge. The detail view shows the summary, both scores with reasons, keyword hits, the body as text, the attachment list (metadata only, never opened) and a pending-analysis state. |
| APP-2 | **Important view** | Lists all important mail with trigger tags and reasons, and a "mark handled" action. Handled mail stays with a tag. The banner and sound stop once nothing new is unhandled. |
| APP-3 | **People + Burn** | Lists people, with unnamed ones flagged. The operator sets or edits a name. Per person: unburned weeks (Sun–Sat) with mail counts and sizes, then the burn flow (§8) and disc history (label, week, date, verified or bad). |
| APP-4 | **Rules + Settings** | Keyword list (add or remove). The sound repeat interval. Run status: the last run's time and result, errors such as "re-authorize Gmail", and the pending-analysis count. |
| APP-5 | Updates | The app picks up each finished run (`DONE`) on its own, with no restart. |

## 8. Burning
| ID | Requirement |
|---|---|
| BRN-1 | Media: **DVD±R 4.7 GB**, with about **4.5 GB** of usable payload. |
| BRN-2 | **One person per disc.** One disc covers mail from **one calendar week (Sunday 00:00 to Saturday 23:59)**, by the mail's **original send time** in operator local time. |
| BRN-3 | Flow: pick a named person, pick one of their weeks with unburned mail, insert a blank disc, type a **disc label** (Latin letters, digits and `_`, at most 32 characters), burn, then **verify by reading back**. |
| BRN-4 | A burn contains **only that week's unburned mail**. Mail that arrives later in an already-burned week goes on a new disc. |
| BRN-5 | Re-burning mail that's already burned is allowed after **one confirmation for the whole burn** ("some of these mails are already burned, continue?"). |
| BRN-6 | If a week doesn't fit on one disc, it's split across several discs. Whole mails stay together, and each disc gets its own `.txt` with only its own mails. |
| BRN-7 | If the burn or verification fails, the disc is recorded as **bad**, its mails stay unburned, and the app asks for a new blank disc to retry. |
| BRN-8 | Mail is marked burned (on disc X) only after verification passes. Burned mail stays local with a badge. |
| BRN-9 | Burning never runs as root; the operator gets access through the `cdrom` group. |

### 8.1 Disc contents (from `formatExample.md`)
The disc holds **no .eml files**. It holds only:
- `MailsFrom<name>.txt`: one file covering every mail on the disc, in date order.
- Every attachment of those mails (all types), named `<Type><n>From<name>.<original extension>`:
  - `Type` is `Image` (`image/*`), `Video` (`video/*`), `PDF` (`application/pdf`) or `File` (anything else).
  - `n` counts each type separately, from 1, across the whole disc, in mail order.
  - `<name>` is the operator-set name (Hebrew allowed). File names are sanitized of `/ \ : * ? " < > |` and control characters.

The text file is **UTF-8 with BOM, with CRLF line endings** (so it opens correctly in Windows Notepad). Each mail is one block, and a line of `==========` separates blocks:

```
mail FROM: <operator-set name>
date and time: DD/MM/YYYY HH:MM
+ 2 pictures + 1 videos + 1 PDFs + 1 other files
Image3From<name>.jpg, Image4From<name>.jpg, Video1From<name>.mp4, PDF1From<name>.pdf, File1From<name>.docx

Details Gmail Added
<every header of the mail exactly as it arrived in the central inbox>

THE MAIL ITSELF
<the original sender's text only>
==========
```
- `date and time` is the original send time in operator local time, on the 24-hour clock.
- The count line hides groups with zero files. With no attachments at all, it reads `+ 0 files` and the file-name line is left out.
- `THE MAIL ITSELF` is the plain-text body, or HTML converted to text. For forwarded mail it's only the innermost original message, without the forwarder's note or "Forwarded message" lines.
- A disc that's part of a split week says nothing extra (no "disc 1 of 2").

## 9. Data and run contract
```
$DATA/config/      keywords.json, settings.json         (written by the app; mounted ro in the VM)
$DATA/secrets/     gmail-token.json (0600)              (mounted ro in the VM)
$DATA/state/       state.json: history_id, seen ids     (mounted ro; promoted by host after a good run)
$DATA/runs/<id>/   run.sqlite, eml/, attachments/, state.json, DONE   (the only writable mount)
$DATA/app/         app.sqlite                           (owned by the desktop app)
```
- The VM writes only to its run folder and closes `run.sqlite` before writing `DONE`. The app ingests finished runs into `app.sqlite`. The VM and the app never open the same SQLite file at once.
- Main records:
  - **person** (email, name or null)
  - **mail** (gmail id, person, original send time, subject, raw path, body text, analysis state)
  - **attachment** (mail, original name, MIME type, size, sha256, path, extracted-text status)
  - **analysis** (summary_he, urgency, urgency_reason_he, threat, threat_reason_he, model)
  - **keyword_hit** (mail, keyword)
  - **important** (mail, triggers, handled_at)
  - **disc** (label, person, week start, status `ok` or `bad`, burned_at, iso sha256)
  - **disc_mail** (disc, mail)
  - **settings** (sound interval)
- The VM's network allows only DNS, Google OAuth and Gmail endpoints, and Ollama.

## 10. Risks
| Risk | Mitigation |
|---|---|
| Rough Hebrew output from a 7–8B model | Accepted. Pick the best model by evaluation. |
| The Testing-mode token expires every 7 days | Re-authorize the day before the demo; IN-9 makes expiry visible. |
| `gmail.modify` is broader than read-only | Code may only remove UNREAD (IN-2), enforced in review by `mail-security-reviewer`. The token stays on the host at 0600 and is mounted read-only. |
| Mail tries to manipulate the model | §6.1 protections, plus adversarial test mails that must still score correctly. |
| A run overflows 10 minutes | Newest-first analysis with carry-over (IN-7), a 9-minute timeout and a lock. |
| Hebrew file names on the disc | Joliet with long names plus Rock Ridge. Check on a Windows PC before the demo. |

## 11. Demo checklist
- [ ] Demo machine: Ubuntu 24.04, `kata-runtime check` passes, `nvidia-smi` works inside the Ollama container, the burner is at `/dev/sr0`, and the operator is in the `cdrom` group.
- [ ] The chosen model is pulled, and the evaluation results are recorded.
- [ ] Gmail is re-authorized within the last 2 days, and the forwarding accounts forward to the central inbox.
- [ ] The timer is enabled, and a manual run has succeeded.
- [ ] People are named, and the keywords are set.
- [ ] Blank DVDs are on hand, and one test disc has been opened on a Windows PC (Hebrew names and text look right).
- [ ] Fixture backup: generated test mails are ready, and switching to fixture mode is rehearsed.

## 12. Stretch features (proposed, not approved)
**Proposed, not approved.** Nothing in this section is approved, and §1–§11 are unchanged by it. Each feature here waits for product-owner approval, and none is built before the Stage 1 gate in `docs/ROADMAP.md` passes. The open questions are listed in the ROADMAP; the answers get recorded here.

### 12.1 Phone alert (PUSH)
| ID | Requirement |
|---|---|
| PUSH-1 | When IMP-4 fires, the desktop app (never the VM) sends one push through ntfy.sh to a random secret topic stored in Settings. |
| PUSH-2 | The push contains only fixed Hebrew text and the count of new important mails: no names, addresses, subjects, summaries, scores or keywords. |
| PUSH-3 | The only allowed outbound host for push is `ntfy.sh`. Settings shows the topic as a QR code and has a "test push" button. |
| PUSH-4 | A failed push is shown in run status and never blocks the banner, the notification or the sound. |

### 12.2 Threat by area (AREA)
| ID | Requirement |
|---|---|
| AREA-1 | The operator manages areas in the Rules screen: a name plus aliases (Hebrew, English, Arabic). |
| AREA-2 | An area is hit when an alias matches the same way as IMP-2 (case-insensitive substring over subject, body and attachment text, ignoring niqqud, harakat and tatweel). The match is computed in code inside the VM, and the model can't override it. |
| AREA-3 | An area's level is the maximum threat score among mails hitting it within a window (default 24 h, set in Settings), shown with its mail count and distinct-person count. |
| AREA-4 | An Areas view lists the areas sorted by level, in colour bands 0–4, 5–7 and 8–10, and drills down to their mails. |
| AREA-5 | There's no map in this stage. A later version may add LLM-extracted places and an offline map, with no online geocoding or tiles. |

### 12.3 Incident correlation (INC)
| ID | Requirement |
|---|---|
| INC-1 | Mails with threat ≥ 5 from at least 2 different people that hit the same area within a time window form one incident. The grouping is computed in the app and is deterministic. |
| INC-2 | The Important view shows each incident with its people, time span, max threat and the member mails' existing Hebrew summaries. |
| INC-3 | No new LLM call is added for incidents. A later LLM brief must run inside the VM under §6.1. |

### 12.4 Writing-pattern and distress signals (STY), after the hackathon
| ID | Requirement |
|---|---|
| STY-1 | Inside the VM, code computes per-mail style features: length, sentence length, language mix, punctuation and emoji rate, greeting and sign-off, send hour and reply latency. |
| STY-2 | The model returns a `distress` score from 0 to 10 with a Hebrew reason, under the same §6.1 protections. |
| STY-3 | The app compares each mail with that person's baseline, which needs at least N earlier mails; until then it shows "no baseline yet". |
| STY-4 | A deviation shows as a "writing pattern change" tag that lists the specific signals. There are no personality labels, and no profile score is stored. |
| STY-5 | Demo fixtures include earlier history for each person, and eval measures the false-positive rate. |
