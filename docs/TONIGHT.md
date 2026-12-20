# Tonight (Sunday 2026-12-20): before build day

Do these in order. Each item says how to check it worked.

## 1. GitHub (5 min)
- [ ] On github.com/hackaton3003/hackaton2026 → Settings → Collaborators, add the 3 teammates' GitHub accounts. Each teammate accepts the invite.
- [ ] Each teammate runs `git clone https://github.com/hackaton3003/hackaton2026.git` on their PC.
- **Check:** each of them runs `git push --dry-run origin HEAD:refs/heads/test-$USER` without a permission error.

## 2. Google Cloud OAuth on the central account, Hackaton1001 (15 min, in a browser)
Signed in as **Hackaton1001**, the central inbox (see `docs/DEMO-MAILS.md`):
- [ ] At console.cloud.google.com → New project ("mail-sentinel"), open APIs & Services → Library → **Gmail API** → Enable.
- [ ] Set up the OAuth consent screen:
  - User type **External**, publishing status **Testing**.
  - App name "Mail Sentinel".
  - Under **Test users**, add the central address.
  - Scopes: leave empty. The app asks for `gmail.modify` at authorization time.
- [ ] Credentials → Create credentials → OAuth client ID → **Desktop app** → Download JSON.
- [ ] Copy the downloaded file to the **demo PC** (USB stick or scp; never email it, never commit it). Once step 4 has created `$DATA`, install it:
  ```
  sudo install -o mailsentinel -g mailsentinel -m 0600 ~/Downloads/<downloaded file>.json /var/lib/mail-sentinel/secrets/client_secret.json
  ```
  Then delete the copy in `~/Downloads`.
- **Check:** `host/bootstrap-demo.sh --check` shows `✓ client_secret.json in place`.
- The actual authorization (`host/gmail-auth.py`, signed in as **1001**) is written by track A tomorrow and run on the demo PC before 17:00. The 7-day token expiry (IN-9) doesn't matter for a same-day demo.

## 3. Forwarding (5 min each, two accounts)
Routing (from `docs/DEMO-MAILS.md`):
- 2002 → 4004 → 1001
- 5005 → 3003 → 1001
- 3003, 4004 and 6006 send their own mails directly to 1001. Gmail doesn't forward mail an account sends itself.

In **Hackaton4004** and in **Hackaton3003**:
- [ ] Settings ⚙ → See all settings → **Forwarding and POP/IMAP** → **Add a forwarding address** → Hackaton1001's address → Next → Proceed.
- [ ] In **1001's** inbox, open Google's confirmation mail and click the link, or copy the code into the forwarding account's settings.
- [ ] Choose **Forward a copy of incoming mail to** 1001, **keep Gmail's copy in the Inbox**, then Save.

**Check:**
- Send a test mail from 2002 to 4004. It arrives in 1001 with From = 2002 and an `X-Forwarded-For` header naming 4004 (Gmail → ⋮ → Show original).
- Do the same for 5005 → 3003.
- Send one direct test mail each from 3003, 4004 and 6006 to 1001.

## 4. Demo PC bootstrap (30–90 min, mostly unattended)
```
git clone https://github.com/hackaton3003/hackaton2026.git && cd hackaton2026
host/bootstrap-demo.sh          # asks before each sudo step; add -y to skip the prompts
```
- If it installs the NVIDIA driver, it stops and asks you to **reboot**. Reboot and run it again.
- If it adds you to the `cdrom` or `mailsentinel` group, log out and back in, then run it again.
- Pulling the models takes about 15 GB. It's safe to leave running.
- **Check:** it ends with `DEMO PC READY`. Paste the summary to the coordinator session tomorrow if any line shows ✗.

## 5. Phone (2 min)
- [ ] Install the **ntfy** app (Android or iOS) on the demo phone.
- [ ] Make a topic: `tr -dc a-z0-9 </dev/urandom | head -c 24; echo`. Keep it private: it is the password, so never commit it.
- [ ] In the phone app, tap **+**, enter the topic, server `ntfy.sh`.
- [ ] Test it: `curl -d "Mail Sentinel: 1 מיילים חשובים חדשים" https://ntfy.sh/<topic>`. It should arrive within seconds.
- Tomorrow, paste the same topic into the app's Settings (the topic field is editable).

## 6. Blank discs and a Windows PC
- [ ] At least 10 DVD±R discs.
- [ ] A Windows PC available at 17:45 for the disc check.
