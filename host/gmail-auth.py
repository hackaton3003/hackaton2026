#!/usr/bin/python3 -I
"""One-time Gmail authorization for Mail Sentinel (PRD IN-1/IN-2/IN-9, CONTRACT §2, gmail-api skill; D117).

Run on the demo PC, once, after setup-host.sh and after client_secret.json is installed (docs/TONIGHT.md §2):

    sudo host/gmail-auth.py

It prints a Google sign-in link. Open it in your own browser, sign in as the central inbox and allow access.
Google then redirects the browser to a one-shot listener on 127.0.0.1, and the script stores the token for the VM.

What it guarantees:
- it asks for `gmail.modify` only, and refuses (and revokes) any grant whose scopes aren't exactly that;
- the stored token has `token_uri = https://oauth2.googleapis.com/token` (the VM refuses any other, D117) and holds
  only the refresh token, never an access token;
- it's written atomically, created with mode 0600 and owned by the service user, in the service's 0700 secrets
  dir under $DATA; a dir with another owner or mode is refused (run setup-host.sh);
- no token, code or secret is ever printed. Standard library only: no third-party code runs as root.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import pwd
import re
import secrets
import stat
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

SVC_USER = "mailsentinel"
DATA = Path(os.environ.get("DATA", "/var/lib/mail-sentinel"))
SCOPE = "https://www.googleapis.com/auth/gmail.modify"
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH_ENDPOINT = "https://oauth2.googleapis.com/token"  # the only token_uri the VM accepts (vm/fetch/gmail.py)
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
CLIENT_FILE = "client_secret.json"
TOKEN_FILE = "gmail-token.json"  # noqa: S105 - a file name, not a secret
WAIT_S = 300  # how long the listener waits for the browser
HTTP_TIMEOUT_S = 20
MAX_CLIENT_BYTES = 64 * 1024
MAX_REPLY_BYTES = 64 * 1024
CLIENT_ID = re.compile(r"^[0-9A-Za-z._-]{1,200}\.apps\.googleusercontent\.com$")
PLAIN = re.compile(r"^[\x21-\x7e]{1,512}$")  # printable ASCII, no spaces: client secret, code, refresh token


class AuthError(Exception):
    """A refusal with a message that is safe to print (it never holds a secret)."""


# ---- files -------------------------------------------------------------------------------------------------------

def open_secrets_dir(d: Path, uid: int) -> int:
    """Open the service's secrets dir once (no symlink) and check the open dir: owned by the service user, mode
    0700. Every later read, write and rename goes through this fd (dir_fd=), so swapping the path for a symlink
    while the script waits for the browser can't move the token elsewhere (code review + security L2, D118)."""
    try:
        dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise AuthError(f"{d} is missing: run host/setup-host.sh first") from None
    except OSError:
        raise AuthError(f"{d} is not a directory (or is a symlink): run host/setup-host.sh") from None
    st = os.fstat(dfd)
    if st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
        os.close(dfd)
        raise AuthError(f"{d} must be owned by {SVC_USER} with mode 0700: run host/setup-host.sh")
    return dfd


def load_client(dfd: int) -> tuple[str, str]:
    """client_id and client_secret of a Desktop-app OAuth client ("installed"), read without following links."""
    name = CLIENT_FILE
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
    except FileNotFoundError:
        raise AuthError(f"{name} is missing: install it as in docs/TONIGHT.md §2") from None
    except OSError as e:
        raise AuthError(f"cannot open {name} ({type(e).__name__}); a symlink is refused") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CLIENT_BYTES:
            raise AuthError(f"{name} is not a regular file of at most 64 KB")
        raw = os.read(fd, MAX_CLIENT_BYTES + 1)
    finally:
        os.close(fd)
    try:
        info = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise AuthError(f"{name} is not valid JSON") from None
    inst = info.get("installed") if isinstance(info, dict) else None
    if not isinstance(inst, dict):
        raise AuthError(f"{name} is not a Desktop-app client (no \"installed\" key): create a Desktop app client ID")
    cid, csec = inst.get("client_id"), inst.get("client_secret")
    if not (isinstance(cid, str) and CLIENT_ID.match(cid)):
        raise AuthError(f"{name}: client_id is missing or malformed")
    if not (isinstance(csec, str) and PLAIN.match(csec)):
        raise AuthError(f"{name}: client_secret is missing or malformed")
    return cid, csec


def token_document(client_id: str, client_secret: str, refresh_token: str) -> bytes:
    """The authorized-user JSON google-auth reads in the VM (Credentials.from_authorized_user_file)."""
    doc = {"type": "authorized_user", "client_id": client_id, "client_secret": client_secret,
           "refresh_token": refresh_token, "token_uri": OAUTH_ENDPOINT, "scopes": [SCOPE]}
    return (json.dumps(doc, indent=1) + "\n").encode("utf-8")


def write_token(dfd: int, data: bytes, uid: int, gid: int) -> None:
    """Atomically replace TOKEN_FILE in the open dir: a new file created 0600 (O_EXCL, no symlink), chowned before
    any byte is written, fsynced, renamed over the old one, and the dir fsynced. A crash leaves the old token or the
    new one. A symlink in the token's place is replaced, never followed."""
    tmp = f".{TOKEN_FILE}.{secrets.token_hex(8)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dfd)
    try:
        try:
            os.fchown(fd, uid, gid)
            os.fchmod(fd, 0o600)  # whatever the umask was
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, TOKEN_FILE, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except FileNotFoundError:
            pass
        raise
    os.fsync(dfd)


# ---- OAuth (installed-app loopback flow with PKCE) ----------------------------------------------------------------

def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)  # 86 chars of [A-Za-z0-9_-], within RFC 7636's 43..128
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def auth_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    q = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
         "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
         "access_type": "offline", "prompt": "consent"}  # consent: Google returns a refresh token every time
    return f"{AUTH_ENDPOINT}?{urllib.parse.urlencode(q)}"


class _Listener(http.server.ThreadingHTTPServer):
    """Loopback listener: answers until a request carries the right state. Each connection has its own daemon
    thread, so a local user holding one open can't delay the browser's redirect or the deadline (security L1, D118).
    """

    daemon_threads = True
    block_on_close = False

    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.expected_state = state
        self.result: tuple[str, str] | None = None  # ("code", value) or ("error", reason); the first one wins
        self.done = threading.Event()
        self._lock = threading.Lock()

    def settle(self, kind: str, value: str) -> None:
        with self._lock:
            if self.result is None:
                self.result = (kind, value)
                self.done.set()


class _Handler(http.server.BaseHTTPRequestHandler):
    server: _Listener
    timeout = 5  # a connection that sends nothing can't hold the one-shot listener

    def do_GET(self) -> None:  # noqa: N802 - http.server's name
        parsed = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(parsed.query, max_num_fields=10)
        state = q.get("state", [""])[0]
        if parsed.path != "/" or not secrets.compare_digest(state.encode(), self.server.expected_state.encode()):
            self._reply(400, "Wrong or stale request. Use the link the script printed.")
            return
        if "error" in q:
            reason = re.sub(r"[^a-z_]", "", q["error"][0])[:40] or "unknown"
            self.server.settle("error", reason)
            self._reply(200, "Google refused the authorization. You can close this tab.")
            return
        code = q.get("code", [""])[0]
        if not PLAIN.match(code):
            self._reply(400, "No authorization code in the request.")
            return
        self.server.settle("code", code)
        self._reply(200, "Mail Sentinel is authorized. You can close this tab and return to the terminal.")

    def _reply(self, status: int, text: str) -> None:
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - never log URLs (they hold the code)
        pass


def wait_for_code(srv: _Listener, wait_s: float = WAIT_S) -> str:
    """Serve in a background thread until a valid answer or the absolute deadline, then stop listening."""
    loop = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    loop.start()
    try:
        if not srv.done.wait(wait_s):
            raise AuthError(f"no answer from the browser within {int(wait_s)} s; run the script again")
    finally:
        srv.shutdown()
    assert srv.result is not None
    kind, value = srv.result
    if kind == "error":
        raise AuthError(f"Google refused the authorization: {value}")
    return value


def http_json(url: str, form: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """POST a form (or GET when form is None) over HTTPS and return the JSON object. Errors carry Google's error
    code only, never the request or the reply."""
    if not url.startswith("https://"):
        raise AuthError("refusing a non-HTTPS endpoint")
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    req = urllib.request.Request(  # noqa: S310 - https checked above
        url, data=data, headers=headers or {}, method="POST" if form is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:  # noqa: S310 - https checked above
            raw = r.read(MAX_REPLY_BYTES + 1)
        if not raw.strip():
            return {}  # e.g. /revoke answers 200 with an empty body
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read(MAX_REPLY_BYTES).decode("utf-8")).get("error")
        except (ValueError, UnicodeDecodeError, AttributeError):
            err = None
        reason = re.sub(r"[^a-z_]", "", err)[:40] if isinstance(err, str) else ""
        raise AuthError(f"{urllib.parse.urlsplit(url).hostname} answered HTTP {e.code} {reason}".rstrip()) from None
    except (urllib.error.URLError, OSError) as e:
        raise AuthError(f"cannot reach {urllib.parse.urlsplit(url).hostname} ({type(e).__name__})") from None
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise AuthError("the reply is not JSON") from None
    if not isinstance(obj, dict):
        raise AuthError("the reply is not a JSON object")
    return obj


def exchange(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str,
             post: Callable[..., dict[str, Any]] = http_json) -> dict[str, Any]:
    return post(OAUTH_ENDPOINT, {"code": code, "client_id": client_id, "client_secret": client_secret,
                                 "redirect_uri": redirect_uri, "grant_type": "authorization_code",
                                 "code_verifier": verifier})


def check_grant(reply: dict[str, Any]) -> str:
    """The refresh token, if the granted scopes are exactly gmail.modify. Raises AuthError otherwise."""
    scopes = reply.get("scope")
    if not isinstance(scopes, str) or set(scopes.split()) != {SCOPE}:
        raise AuthError("the granted scopes are not exactly gmail.modify; nothing was stored")
    rt = reply.get("refresh_token")
    if not (isinstance(rt, str) and PLAIN.match(rt)):
        raise AuthError("Google returned no refresh token; remove the app's access at "
                        "myaccount.google.com/permissions and run the script again")
    return rt


def revoke(reply: dict[str, Any], post: Callable[..., dict[str, Any]] = http_json) -> None:
    """Best effort: a grant we refuse shouldn't stay usable."""
    tok = reply.get("refresh_token") or reply.get("access_token")
    if isinstance(tok, str) and tok:
        try:
            post(REVOKE_ENDPOINT, {"token": tok})
        except AuthError:
            print("warning: could not revoke the refused grant; remove it at myaccount.google.com/permissions",
                  file=sys.stderr)


def account(reply: dict[str, Any], get: Callable[..., dict[str, Any]] = http_json) -> str | None:
    """The authorized address (a read-only profile call), so the operator can see the right inbox was used."""
    at = reply.get("access_token")
    if not isinstance(at, str) or not at:
        return None
    try:
        addr = get(PROFILE_URL, None, {"Authorization": f"Bearer {at}"}).get("emailAddress")
    except AuthError:
        return None
    return addr if isinstance(addr, str) and re.fullmatch(r"[\x21-\x7e]{3,320}", addr) else None


# ---- main ------------------------------------------------------------------------------------------------------------

def authorize(data_dir: Path, uid: int, gid: int, *, post: Callable[..., dict[str, Any]] = http_json,
              wait_s: float = WAIT_S, on_url: Callable[[str], None] | None = None) -> tuple[Path, str | None]:
    sdir = data_dir / "secrets"
    dfd = open_secrets_dir(sdir, uid)
    try:
        who = _authorize(dfd, uid, gid, post=post, wait_s=wait_s, on_url=on_url)
    finally:
        os.close(dfd)
    return sdir / TOKEN_FILE, who


def _authorize(dfd: int, uid: int, gid: int, *, post: Callable[..., dict[str, Any]], wait_s: float,
               on_url: Callable[[str], None] | None) -> str | None:
    client_id, client_secret = load_client(dfd)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    srv = _Listener(state)
    try:
        redirect_uri = f"http://127.0.0.1:{srv.server_address[1]}/"
        (on_url or _show_url)(auth_url(client_id, redirect_uri, state, challenge))
        code = wait_for_code(srv, wait_s)
    finally:
        srv.server_close()
    reply = exchange(client_id, client_secret, code, verifier, redirect_uri, post)
    try:
        refresh_token = check_grant(reply)
    except AuthError:
        revoke(reply, post)
        raise
    who = account(reply, post)
    write_token(dfd, token_document(client_id, client_secret, refresh_token), uid, gid)
    return who


def _show_url(url: str) -> None:
    print("Open this link in your browser, sign in as the central inbox and allow access:\n", file=sys.stderr)
    print(url, file=sys.stderr)
    print(f"\nWaiting up to {WAIT_S // 60} minutes for the browser ...", file=sys.stderr)


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print(__doc__, file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("gmail-auth: run it with sudo (the token must belong to the service user)", file=sys.stderr)
        return 1
    try:
        pw = pwd.getpwnam(SVC_USER)
    except KeyError:
        print(f"gmail-auth: service user {SVC_USER} is missing: run host/setup-host.sh", file=sys.stderr)
        return 1
    os.umask(0o077)
    try:
        path, who = authorize(DATA, pw.pw_uid, pw.pw_gid)
    except AuthError as e:
        print(f"gmail-auth: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("gmail-auth: interrupted; nothing was stored", file=sys.stderr)
        return 130
    print(f"gmail-auth: token stored in {path} (0600, {SVC_USER}).", file=sys.stderr)
    print(f"gmail-auth: authorized inbox: {who}" if who else
          "gmail-auth: warning: could not read the inbox address; check it's the central inbox", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
