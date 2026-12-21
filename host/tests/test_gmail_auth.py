"""host/gmail-auth.py (D117): scope, token_uri, file safety and the loopback flow, with Google mocked."""

import base64
import hashlib
import importlib.util
import json
import os
import socket
import stat
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

HOST = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("gmail_auth", HOST / "gmail-auth.py")
ga = importlib.util.module_from_spec(_spec)
sys.modules["gmail_auth"] = ga
_spec.loader.exec_module(ga)

UID, GID = os.getuid(), os.getgid()
CID = "123-abc.apps.googleusercontent.com"
CSEC = "GOCSPX-client-secret"
REFRESH = "1//refresh-token-value"
MODIFY = "https://www.googleapis.com/auth/gmail.modify"


@pytest.fixture
def data(tmp_path):
    sdir = tmp_path / "secrets"
    sdir.mkdir(mode=0o700)
    sdir.chmod(0o700)
    (sdir / ga.CLIENT_FILE).write_text(json.dumps({"installed": {"client_id": CID, "client_secret": CSEC}}))
    return tmp_path


def token_path(data):
    return data / "secrets" / ga.TOKEN_FILE


# ---- secrets dir and client file ---------------------------------------------------------------------------------

@pytest.fixture
def sfd(data):
    fd = ga.open_secrets_dir(data / "secrets", UID)
    yield fd
    os.close(fd)


def test_secrets_dir_must_be_owned_0700_and_real(tmp_path):
    d = tmp_path / "s"
    with pytest.raises(ga.AuthError, match="missing"):
        ga.open_secrets_dir(d, UID)
    d.mkdir()
    d.chmod(0o755)
    with pytest.raises(ga.AuthError, match="0700"):
        ga.open_secrets_dir(d, UID)
    d.chmod(0o700)
    os.close(ga.open_secrets_dir(d, UID))
    with pytest.raises(ga.AuthError, match="0700"):
        ga.open_secrets_dir(d, UID + 1)
    link = tmp_path / "link"
    link.symlink_to(d)
    with pytest.raises(ga.AuthError, match="symlink"):
        ga.open_secrets_dir(link, UID)


def test_client_must_be_a_desktop_app_file(data, sfd, tmp_path):
    p = data / "secrets" / ga.CLIENT_FILE
    assert ga.load_client(sfd) == (CID, CSEC)
    p.write_text(json.dumps({"web": {"client_id": CID, "client_secret": CSEC}}))
    with pytest.raises(ga.AuthError, match="Desktop"):
        ga.load_client(sfd)
    p.write_text(json.dumps({"installed": {"client_id": "evil.example.com", "client_secret": CSEC}}))
    with pytest.raises(ga.AuthError, match="client_id"):
        ga.load_client(sfd)
    p.write_text(json.dumps({"installed": {"client_id": CID, "client_secret": "has space"}}))
    with pytest.raises(ga.AuthError, match="client_secret"):
        ga.load_client(sfd)
    p.write_bytes(b"x" * (ga.MAX_CLIENT_BYTES + 1))
    with pytest.raises(ga.AuthError, match="64 KB"):
        ga.load_client(sfd)
    real = tmp_path / "real.json"
    real.write_text(json.dumps({"installed": {"client_id": CID, "client_secret": CSEC}}))
    p.unlink()
    p.symlink_to(real)
    with pytest.raises(ga.AuthError, match="symlink"):
        ga.load_client(sfd)


# ---- request, grant and token document ---------------------------------------------------------------------------

def test_auth_url_asks_for_gmail_modify_only_with_pkce():
    verifier, challenge = ga.pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    u = urllib.parse.urlsplit(ga.auth_url(CID, "http://127.0.0.1:5555/", "st", challenge))
    assert (u.scheme, u.hostname) == ("https", "accounts.google.com")
    q = dict(urllib.parse.parse_qsl(u.query))
    assert q == {"client_id": CID, "redirect_uri": "http://127.0.0.1:5555/", "response_type": "code",
                 "scope": MODIFY, "state": "st", "code_challenge": challenge, "code_challenge_method": "S256",
                 "access_type": "offline", "prompt": "consent"}


@pytest.mark.parametrize("scope", [f"{MODIFY} https://www.googleapis.com/auth/gmail.readonly",
                                   "https://mail.google.com/", "", None, f"{MODIFY} openid"])
def test_any_scope_but_exactly_gmail_modify_is_refused(scope):
    with pytest.raises(ga.AuthError, match="exactly gmail.modify"):
        ga.check_grant({"scope": scope, "refresh_token": REFRESH})


def test_exact_scope_needs_a_refresh_token():
    assert ga.check_grant({"scope": MODIFY, "refresh_token": REFRESH}) == REFRESH
    assert ga.check_grant({"scope": f" {MODIFY}  {MODIFY} ", "refresh_token": REFRESH}) == REFRESH
    with pytest.raises(ga.AuthError, match="no refresh token"):
        ga.check_grant({"scope": MODIFY})


def test_token_document_pins_googles_token_uri_and_holds_no_access_token():
    doc = json.loads(ga.token_document(CID, CSEC, REFRESH))
    assert doc == {"type": "authorized_user", "client_id": CID, "client_secret": CSEC, "refresh_token": REFRESH,
                   "token_uri": "https://oauth2.googleapis.com/token", "scopes": [MODIFY]}


# ---- writing the token -------------------------------------------------------------------------------------------

def test_write_token_is_0600_atomic_and_replaces_the_old_one(data, sfd):
    sdir = data / "secrets"
    old = os.umask(0)
    try:
        ga.write_token(sfd, b"first", UID, GID)
        ga.write_token(sfd, b"second", UID, GID)
    finally:
        os.umask(old)
    p = token_path(data)
    st = os.lstat(p)
    assert stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600 and st.st_uid == UID
    assert p.read_bytes() == b"second"
    assert sorted(f.name for f in sdir.iterdir()) == sorted([ga.CLIENT_FILE, ga.TOKEN_FILE])  # no temp left


def test_write_token_replaces_a_symlink_never_writes_through_it(data, sfd, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("untouched")
    token_path(data).symlink_to(target)
    ga.write_token(sfd, b"tok", UID, GID)
    assert target.read_text() == "untouched"
    assert not token_path(data).is_symlink() and token_path(data).read_bytes() == b"tok"


def test_failed_write_leaves_no_temp_and_the_old_token(data, sfd, monkeypatch):
    sdir = data / "secrets"
    ga.write_token(sfd, b"old", UID, GID)

    def boom(fd):
        raise OSError("disk full")

    monkeypatch.setattr(ga.os, "fsync", boom)
    with pytest.raises(OSError):
        ga.write_token(sfd, b"new", UID, GID)
    assert token_path(data).read_bytes() == b"old"
    assert sorted(f.name for f in sdir.iterdir()) == sorted([ga.CLIENT_FILE, ga.TOKEN_FILE])


# ---- the whole flow ----------------------------------------------------------------------------------------------

class FakeGoogle:
    def __init__(self, scope=MODIFY, profile=None):
        self.scope, self.profile, self.calls = scope, profile, []

    def __call__(self, url, form=None, headers=None):
        self.calls.append((url, form, headers))
        if url == ga.OAUTH_ENDPOINT:
            return {"access_token": "ya29.access", "refresh_token": REFRESH, "scope": self.scope,
                    "expires_in": 3599, "token_type": "Bearer"}
        if url == ga.REVOKE_ENDPOINT:
            return {}
        if url == ga.PROFILE_URL:
            if self.profile is None:
                raise ga.AuthError("gmail.googleapis.com answered HTTP 403")
            return {"emailAddress": self.profile}
        raise AssertionError(url)


def browser(requests):
    """on_url callback: a 'browser' that follows the redirect with the given query strings, in order."""
    seen = {}

    def on_url(url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        seen.update(q)

        def go():
            for make in requests:
                try:
                    urllib.request.urlopen(q["redirect_uri"] + "?" + make(q), timeout=5).read()  # noqa: S310
                except urllib.error.HTTPError as e:
                    seen.setdefault("statuses", []).append(e.code)

        threading.Thread(target=go, daemon=True).start()

    return on_url, seen


def ok(q):
    return urllib.parse.urlencode({"state": q["state"], "code": "4/auth-code", "scope": MODIFY})


def test_full_flow_stores_the_token_and_reports_the_inbox(data, capsys):
    g = FakeGoogle(profile="central@example.com")
    wrong = lambda q: urllib.parse.urlencode({"state": "forged", "code": "4/evil"})  # noqa: E731
    on_url, seen = browser([wrong, ok])
    path, who = ga.authorize(data, UID, GID, post=g, wait_s=10, on_url=on_url)
    assert who == "central@example.com" and seen.get("statuses") == [400]
    doc = json.loads(path.read_text())
    assert doc["refresh_token"] == REFRESH and doc["token_uri"] == ga.OAUTH_ENDPOINT and "token" not in doc
    assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
    (url, form, _), *_ = g.calls
    assert url == ga.OAUTH_ENDPOINT and form["code"] == "4/auth-code"  # the forged code was never exchanged
    assert form["redirect_uri"] == seen["redirect_uri"] and form["grant_type"] == "authorization_code"
    assert base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode() \
        == seen["code_challenge"]
    out = capsys.readouterr()
    assert "4/auth-code" not in out.err + out.out and REFRESH not in out.err + out.out


def test_over_scoped_grant_is_revoked_and_nothing_stored(data):
    g = FakeGoogle(scope=f"{MODIFY} https://mail.google.com/")
    on_url, _ = browser([ok])
    with pytest.raises(ga.AuthError, match="exactly gmail.modify"):
        ga.authorize(data, UID, GID, post=g, wait_s=10, on_url=on_url)
    assert [c[0] for c in g.calls] == [ga.OAUTH_ENDPOINT, ga.REVOKE_ENDPOINT]
    assert g.calls[1][1] == {"token": REFRESH}
    assert not token_path(data).exists()


def test_refused_consent_stores_nothing(data):
    g = FakeGoogle()
    on_url, _ = browser([lambda q: urllib.parse.urlencode({"state": q["state"], "error": "access_denied"})])
    with pytest.raises(ga.AuthError, match="access_denied"):
        ga.authorize(data, UID, GID, post=g, wait_s=10, on_url=on_url)
    assert g.calls == [] and not token_path(data).exists()


def test_no_browser_answer_times_out(data):
    with pytest.raises(ga.AuthError, match="no answer"):
        ga.authorize(data, UID, GID, post=FakeGoogle(), wait_s=0.3, on_url=lambda url: None)
    assert not token_path(data).exists()


def test_profile_failure_still_stores_but_reports_no_inbox(data):
    on_url, _ = browser([ok])
    path, who = ga.authorize(data, UID, GID, post=FakeGoogle(profile=None), wait_s=10, on_url=on_url)
    assert who is None and path.exists()


def test_bad_secrets_dir_stops_before_any_network(data):
    (data / "secrets").chmod(0o750)
    g = FakeGoogle()
    with pytest.raises(ga.AuthError, match="0700"):
        ga.authorize(data, UID, GID, post=g, wait_s=1, on_url=lambda url: pytest.fail("no URL expected"))
    assert g.calls == []


def test_dir_swapped_while_waiting_doesnt_move_the_token(data, tmp_path):
    """Code review + security L2 (D118): the token goes into the dir that was checked, not where the path points
    by the time the browser answers."""
    sdir = data / "secrets"
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    moved = data / "moved"

    def on_url(url):
        sdir.rename(moved)
        sdir.symlink_to(decoy)
        browser([ok])[0](url)

    ga.authorize(data, UID, GID, post=FakeGoogle(), wait_s=10, on_url=on_url)
    assert list(decoy.iterdir()) == []
    assert json.loads((moved / ga.TOKEN_FILE).read_text())["refresh_token"] == REFRESH


def test_a_held_connection_doesnt_block_the_redirect(data):
    """Security L1 (D118): a local user holding a connection open can't stall the browser's answer."""
    held = []

    def on_url(url):
        port = int(urllib.parse.urlsplit(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
                                         ["redirect_uri"]).port)
        s = socket.create_connection(("127.0.0.1", port))
        s.sendall(b"GET /?state=")  # and nothing more
        held.append(s)
        browser([ok])[0](url)

    try:
        ga.authorize(data, UID, GID, post=FakeGoogle(), wait_s=4, on_url=on_url)
    finally:
        for s in held:
            s.close()
    assert token_path(data).exists()


def test_empty_reply_is_an_empty_object(monkeypatch):
    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b""

    monkeypatch.setattr(ga.urllib.request, "urlopen", lambda req, timeout: R())
    assert ga.http_json(ga.REVOKE_ENDPOINT, {"token": "x"}) == {}


def test_http_json_refuses_plain_http():
    with pytest.raises(ga.AuthError, match="non-HTTPS"):
        ga.http_json("http://oauth2.googleapis.com/token", {})


def test_main_refuses_without_root(monkeypatch, capsys):
    monkeypatch.setattr(ga.os, "geteuid", lambda: 1000)
    assert ga.main(["gmail-auth.py"]) == 1
    assert "sudo" in capsys.readouterr().err
