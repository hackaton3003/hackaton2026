---
name: gmail-api
description: Read the central Gmail inbox with the Gmail API (gmail.modify scope, used only to remove the UNREAD label after analysis). Covers OAuth installed-app setup, token storage, the first run starting from now, incremental sync with history.list, raw message fetch, mark-as-read and quota. Use when writing or debugging the mail fetcher in vm/, setting up Google Cloud credentials, or when sync misses or duplicates mail. Spec: docs/PRD.md section 3 (IN-1..IN-9).
---

# Gmail API

## One-time setup (host, not in the VM)
1. In Google Cloud console, create a project and enable the **Gmail API**.
2. Under OAuth consent screen, set the user type to **External** and the status to **Testing**. Add the central Gmail address as a **test user**.
3. Under Credentials, create an **OAuth client ID** of type **Desktop app** and download `client_secret.json`.
4. Run the authorization once on the host (`host/gmail-auth.py`):
   ```python
   from google_auth_oauthlib.flow import InstalledAppFlow
   SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
   creds = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES).run_local_server(port=0)
   open(TOKEN, "w").write(creds.to_json())   # then chmod 600
   ```
5. Store the token at `/var/lib/mail-sentinel/secrets/gmail-token.json` with mode 0600. It's mounted read-only into each VM run.

**Watch out:** in Testing status, Google expires refresh tokens after **7 days**. Re-authorize within 2 days of the demo. On `invalid_grant`, fail the run with the error code `GMAIL_REAUTH`, which the app shows as "re-authorize Gmail" (IN-9).

## The one allowed modification (IN-2)
The scope is `gmail.modify`, but the code may call exactly one modifying method:
```python
gmail.users().messages().modify(userId="me", id=mid, body={"removeLabelIds": ["UNREAD"]}).execute()
```
- Call it only after the mail's `.eml` is written **and** its analysis is stored in the run DB. If analysis is still pending (IN-7), leave the mail UNREAD.
- **Never** call `trash`, `delete`, `batchDelete`, `send`, `drafts.*`, `labels.*`, `insert`, `import`, or `modify` with any other label. `mail-security-reviewer` checks this.
- Fixture mode (`MAIL_SOURCE=fixtures`) never builds a Gmail client at all.

## Inside the VM: refresh and build the client
```python
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
creds = Credentials.from_authorized_user_file("/secrets/gmail-token.json", SCOPES)
if not creds.valid: creds.refresh(Request())     # the token file is ro: keep refreshed creds in memory only
gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
```

## Sync algorithm
State in `/state/state.json`: `{"history_id": "...", "last_internal_date": 0, "seen_ids": [...], "pending_ids": [...]}`.
1. **No state (first run, IN-4):** save `users.getProfile()["historyId"]` into `/out/state.json` and **fetch nothing**. Only mail that arrives afterwards counts.
2. **Incremental:** `users.history.list(userId="me", startHistoryId=h, historyTypes=["messageAdded"], labelId="INBOX")`, paging through results and collecting `messagesAdded[].message.id`. Add `pending_ids` from earlier runs.
3. **HTTP 404 on history.list** means the startHistoryId is outside the available range. Fall back to `users.messages.list(q="in:inbox after:<last_internal_date in seconds>")`, skip `seen_ids`, and set a new history_id from `getProfile()`.
4. Detection uses history, never `is:unread` (IN-5), so mail opened on Gmail's website isn't missed.
5. For each new id: `users.messages.get(userId="me", id=id, format="raw")`, base64url-decode `raw`, and write `/out/eml/<id>.eml` byte for byte. Record `internalDate`. Gmail labels aren't used for importance (AN-7).
6. Analyze newest first. Mark as read the ones finished in this run, and carry the rest over in `pending_ids` (IN-7).
7. Write the newest `historyId` into `/out/state.json`. The host promotes it only if the run finished (`DONE`).

## Quota and errors
- Costs: `messages.get` is 20 units, but **60 with `format=raw`**. `history.list` costs 2, `messages.list` 5 and `messages.modify` 5. The limit is **6,000 units per minute per user**, so add a simple rate limiter.
- Retry 429 and 5xx with exponential backoff and jitter. A 401 after refresh, or `invalid_grant`, means `GMAIL_REAUTH`.
- `internalDate` is when the central inbox received the mail. The week used for burning comes from the **original send time** instead; see [[mail-forensics]].
