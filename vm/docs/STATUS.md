# Track A status (one session does all of track A)

**As of 2026-12-21 ~17:00.** Replace this file at the end of each session; don't append.
PRs #12, #25 and #32 (Gate 1) are merged. The coordinator's to-do list is on issue #20 (comments starting `[A]`,
the latest at 14:30Z). Gate 1's dev-PC part is verified on main; the demo-PC items run in Gate 2 with the PO.

## Now: `track-a-gmail-auth` (PO: top priority, Gate 3 needs it)
`host/gmail-auth.py` + the token owner/mode check in `run-once.sh` + the `token_uri` check in `build_gmail` (D117).
Reviews: `/code-review high` (1 nit) + `mail-security-reviewer` (0 HIGH/MED, 4 LOW): nit, LOW 1, 2 and the note fixed
(D118); LOW 3 (token check-then-mount race) and LOW 4 (old refresh token not revoked) noted in D118.

## Next, in the coordinator's order (issue #20, 14:30Z)
1. The hang: `_STYLE_BLOCK` in `htmltext.py` is quadratic (~470 s for 1 MB of `<style>`); same for `_RULE`.
2. `_valid_addr` (`attribution.py`) must apply the app's `ok_email` rule (no Cc/Cf, ≤ 320 chars) or give UNKNOWN.
3. Host: `ReloadPropagatedFrom=nftables.service` + `ExecReload=` on the firewall unit (MEDIUM); `nerdctl rm -f`
   leftover `^mailvm-` after the lock; flush google4 before setup-host exits.
4. AN-8 hidden text: unclosed `<head>`/`<title>`, unanchored `height|width:0`, `font-size:0` wrapper, `aria-hidden`,
   padding past the caps (fail closed with INJ `hidden`).
5. Later: token check-then-mount race (D118 LOW 3); year-9999 `Date:` overflow; `_score` `isdigit`; rfc822 leaf
   (BRN-12); patrol FUTURE_SKEW on comparisons; firewall-up.sh takes the lock; `chown -h`; systemd hardening; TZ-pinned poison test; free-space check.
- Test: `test_typical_mail_under_5_ms` fails on the coordinator PC (~5 ms): loosen it or time one typical scan.
Live starts once gmail-auth and the hang fix are merged.

## Checks (system `/usr/bin/python3`)
- `cd vm && /usr/bin/python3 -m pytest tests/unit -q`: 577 passed, 3 skipped, ~5.8 s. `ruff check vm` clean.
- `python3 -m pytest host/tests -q`: 157 passed, ~16 s. `ruff check host/` clean.

## Open for the PO (answers come on issue #20)
D103 (run-now during a run queues one request); shared Google IPs (SNI); the VM reaches all of Ollama's API.

## Demo PC (Gate 2/3)
1. Gate 1 demo items: `vm/docs/STATUS-flow2.md` "Demo PC checklist".
2. Gmail: `client_secret.json` installed (TONIGHT §2), then `sudo host/gmail-auth.py`, open the printed link in the
   desktop browser, sign in as the central inbox (1001), allow. It prints the authorized inbox address. Then one
   Gmail run: no `refusing the Gmail token` in the journal, and `run_info.result = ok`.
