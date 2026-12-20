# Tonight (Sunday 2026-12-20): before build day

Do these in order. Each item says how to check it worked.

## 1. GitHub (5 min)
- [ ] On github.com/hackaton3003/hackaton2026 → Settings → Collaborators, add the 3 teammates' GitHub accounts. Each teammate accepts the invite.
- [ ] Each teammate runs `git clone https://github.com/hackaton3003/hackaton2026.git` on their PC.
- **Check:** each of them runs `git push --dry-run origin HEAD:refs/heads/test-$USER` without a permission error.

## 2. Google Cloud OAuth on the central account, Hackaton3003 (15 min, in a browser)
Signed in as the **central** account:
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
- The actual authorization (`host/gmail-auth.py`) is written by track A tomorrow and run on the demo PC before 17:00. The 7-day token expiry (IN-9) doesn't matter for a same-day demo.

## 3. Forwarding from the 5 worker accounts (5 min each)
In each of **Hackaton1001, 2002, 4004, 5005 and 6006**, signed in to Gmail:
- [ ] Settings ⚙ → See all settings → **Forwarding and POP/IMAP** → **Add a forwarding address** → enter the central address → Next → Proceed.
- [ ] In the **central** inbox, open the confirmation mail from Google and click the link, or copy its code into the worker's settings.
- [ ] Back in the worker's settings, choose **Forward a copy of incoming mail to** the central address and **keep Gmail's copy in the Inbox**, then Save.

Important: Gmail forwarding forwards mail that the worker account **receives**. For the demo the worker must **send** mail, and sent mail isn't forwarded. So pick one way for the demo mails to reach the central inbox:
- **(a) recommended:** each worker sends its demo mails **to the central address directly**. The From is the worker (PER-1 "direct").
- **(b)** a teammate sends mail **to** the worker account, which auto-forwards it to the central inbox (PER-1 "autoforward"). The From is then the teammate, not the worker.

Keep forwarding set up anyway: it demonstrates the PRD scenario.
- **Check:** send one test mail from each worker to the central address, and see it arrive.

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
- [ ] Install the **ntfy** app (Android or iOS) on the demo phone. You'll subscribe to the topic tomorrow, once the app shows its QR code in Settings.

## 6. Blank discs and a Windows PC
- [ ] At least 10 DVD±R discs.
- [ ] A Windows PC available at 17:45 for the disc check.
