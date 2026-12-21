"""Fetch (PRD IN-2, IN-4, IN-5, IN-7, IN-8, IN-9) against a fake Gmail service. No network, no google libs needed."""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

import pytest

from fetch import source as src
from fetch.fixtures import FixtureSource
from fetch.gmail import OAUTH_ENDPOINT, GmailSource
from fetch.source import GmailReauthError, GmailUnreachable, StateError, load_state, make_source

VM = Path(__file__).resolve().parents[2]


class HttpError(Exception):
    """Shape of googleapiclient.errors.HttpError: e.resp.status, e.content (JSON bytes), e.error_details."""

    def __init__(self, status: int, reason: str = "") -> None:
        super().__init__(f"HTTP {status}")
        self.resp = type("Resp", (), {"status": status})()
        self.content = json.dumps({"error": {"code": status, "errors": [{"reason": reason}]}}).encode()
        self.error_details = [{"reason": reason}] if reason else ""


class Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeGmail:
    """users().{getProfile, history().list, messages().{list,get,modify}} with a call log."""

    def __init__(self, mails: dict[str, int], history_pages=None, history_error=None, list_ids=None):
        self.mails = mails  # id -> internalDate ms
        self.history_pages = history_pages or []
        self.history_error = history_error
        self.list_ids = list_ids or []
        self.calls: list[tuple[str, dict]] = []
        self.get_errors: dict[str, list[Exception]] = {}
        self.profile_history = "9000"

    def users(self):
        return self

    def history(self):
        return _Ns(list=self._history_list)

    def messages(self):
        return _Ns(list=self._messages_list, get=self._get, modify=self._modify)

    def getProfile(self, **kw):  # noqa: N802 - Gmail API name
        self.calls.append(("getProfile", kw))
        return Req(lambda: {"historyId": self.profile_history, "emailAddress": "x"})

    def _history_list(self, **kw):
        self.calls.append(("history.list", kw))

        def run():
            if self.history_error:
                raise self.history_error
            i = int(kw.get("pageToken", 0))
            page = dict(self.history_pages[i])
            if i + 1 < len(self.history_pages):
                page["nextPageToken"] = str(i + 1)
            return page

        return Req(run)

    def _messages_list(self, **kw):
        self.calls.append(("messages.list", kw))
        return Req(lambda: {"messages": [{"id": i} for i in self.list_ids]})

    def _get(self, **kw):
        self.calls.append(("messages.get", kw))

        def run():
            errs = self.get_errors.get(kw["id"])
            if errs:
                raise errs.pop(0)
            if kw["id"] not in self.mails:
                raise HttpError(404)
            raw = f"From: a@x.example\r\nSubject: {kw['id']}\r\n\r\nbody".encode()
            return {"id": kw["id"], "raw": base64.urlsafe_b64encode(raw).decode().rstrip("="),
                    "internalDate": str(self.mails[kw["id"]])}

        return Req(run)

    def _modify(self, **kw):
        self.calls.append(("messages.modify", kw))
        return Req(lambda: {})

    def ops(self, name):
        return [kw for op, kw in self.calls if op == name]


class _Ns:
    def __init__(self, **fns):
        self.__dict__.update(fns)


def added(*ids):
    return {"history": [{"messagesAdded": [{"message": {"id": i, "labelIds": ["INBOX", "UNREAD"]}}]} for i in ids],
            "historyId": "8000"}


def gmail(svc, state):
    return GmailSource(svc, state, sleep=lambda s: None, wall=lambda: 1_766_000_000.0)


STATE = {"history_id": "7000", "last_internal_date": 1000, "seen_ids": ["s1"], "pending_ids": []}


# ---------------------------------------------------------------- IN-4 first run


@pytest.mark.parametrize("state", [None, {"seen_ids": [], "pending_ids": []}])
def test_first_run_records_history_id_and_fetches_nothing(state):
    svc = FakeGmail({"m1": 5})
    s = gmail(svc, state)
    assert s.fetch() == []
    assert s.first_run
    assert not svc.ops("messages.get") and not svc.ops("history.list")
    st = s.next_state([], [])
    assert st["history_id"] == "9000"
    assert st["last_internal_date"] == 1_766_000_000_000  # "now": a later 404 fallback never backfills
    assert (st["seen_ids"], st["pending_ids"]) == ([], [])


# ---------------------------------------------------------------- incremental (IN-5) + newest first (IN-7)


def test_incremental_history_newest_first_skips_seen():
    svc = FakeGmail({"a": 100, "b": 300, "c": 200, "s1": 50},
                    history_pages=[added("a", "s1"), added("b", "c")])
    s = gmail(svc, STATE)
    got = s.fetch()
    assert [m.gmail_id for m in got] == ["b", "c", "a"]
    assert got[0].raw.startswith(b"From: a@x.example") and got[0].internal_date == 300
    h = svc.ops("history.list")
    assert h[0] == {"userId": "me", "startHistoryId": "7000", "historyTypes": ["messageAdded"], "labelId": "INBOX"}
    assert h[1]["pageToken"] == "1"
    assert all(kw["format"] == "raw" for kw in svc.ops("messages.get"))
    assert not svc.ops("messages.list")  # detection is by history, never is:unread


def test_carry_over_pending_and_state():
    svc = FakeGmail({"new": 5000, "old": 100}, history_pages=[added("new")])
    s = gmail(svc, {**STATE, "pending_ids": ["old"]})
    got = s.fetch()
    assert [m.gmail_id for m in got] == ["new", "old"]
    st = s.next_state(analyzed_ids=["new"], pending_ids=["old"])
    assert st == {"history_id": "8000", "last_internal_date": 5000, "seen_ids": ["s1", "new"], "pending_ids": ["old"]}


def test_fetch_cap_carries_rest_over_without_rows():
    svc = FakeGmail({i: n for n, i in enumerate("abcde")}, history_pages=[added(*"abcde")])
    s = GmailSource(svc, STATE, sleep=lambda x: None, max_fetch=2)
    got = s.fetch()
    assert [m.gmail_id for m in got] == ["e", "d"]
    assert s.next_state(["e", "d"], [])["pending_ids"] == ["c", "b", "a"]


def test_message_deleted_since_arrival_is_skipped():
    svc = FakeGmail({"a": 1}, history_pages=[added("a", "gone")])
    assert [m.gmail_id for m in gmail(svc, STATE).fetch()] == ["a"]


# ---------------------------------------------------------------- IN-4 404 fallback


def test_history_404_falls_back_to_list_after_last_time():
    svc = FakeGmail({"x": 2000, "s1": 900}, history_error=HttpError(404), list_ids=["x", "s1"])
    s = gmail(svc, STATE)
    got = s.fetch()
    assert [m.gmail_id for m in got] == ["x"]
    assert svc.ops("messages.list")[0]["q"] == "in:inbox after:0"  # 1000 ms -> 1 s, minus 1 s of slack
    # "now" taken before listing, so mail arriving during the listing is caught by the next history.list
    names = [op for op, _ in svc.calls]
    assert names.index("getProfile") < names.index("messages.list")
    assert s.next_state(["x"], [])["history_id"] == "9000"


def test_404_fallback_with_no_processed_time_never_backfills():
    svc = FakeGmail({"x": 1}, history_error=HttpError(404), list_ids=["x"])
    assert gmail(svc, {**STATE, "last_internal_date": 0}).fetch() == []
    assert not svc.ops("messages.list")


def test_other_history_errors_fail_the_run():
    svc = FakeGmail({}, history_error=HttpError(400))
    with pytest.raises(HttpError):
        gmail(svc, STATE).fetch()


# ---------------------------------------------------------------- IN-9 reauth, retries


def test_401_is_gmail_reauth():
    svc = FakeGmail({}, history_error=HttpError(401))
    with pytest.raises(GmailReauthError):
        gmail(svc, STATE).fetch()


def test_invalid_grant_is_gmail_reauth():
    class RefreshError(Exception):
        pass

    svc = FakeGmail({}, history_error=RefreshError("invalid_grant: Token has been expired or revoked."))
    with pytest.raises(GmailReauthError):
        gmail(svc, STATE).fetch()


def test_build_gmail_refresh_failure_is_reauth(monkeypatch, tmp_path):
    pytest.importorskip("google.oauth2.credentials")
    from fetch.gmail import build_gmail

    with pytest.raises(GmailReauthError):
        build_gmail(tmp_path / "missing-token.json")


def test_build_gmail_uses_static_discovery(monkeypatch, tmp_path):
    """www.googleapis.com isn't allowlisted: the bundled discovery doc must be used, never fetched."""

    built: list[dict] = []

    class Creds:
        valid = True

        token_uri = OAUTH_ENDPOINT

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            assert scopes == ["https://www.googleapis.com/auth/gmail.modify"]
            return cls()

    def build(service, version, **kw):
        built.append({"service": service, "version": version, **kw})
        return "svc"

    _fake_google(monkeypatch, Creds, build)
    from fetch.gmail import REQUEST_TIMEOUT_S, build_gmail

    assert build_gmail(tmp_path / "token.json") == "svc"
    assert built == [{"service": "gmail", "version": "v1", "http": built[0]["http"],
                      "cache_discovery": False, "static_discovery": True}]
    assert "discoveryServiceUrl" not in built[0]
    assert built[0]["http"].http.timeout == REQUEST_TIMEOUT_S  # SCHED-8: the API calls share the timed transport


class TransportError(Exception):  # stands in for google.auth.exceptions.TransportError
    pass


TransportError.__module__ = "google.auth.exceptions"


def _fake_google(monkeypatch, creds, build=lambda *a, **kw: "svc"):
    import types

    class AuthorizedHttp:
        def __init__(self, credentials, http):
            self.credentials, self.http = credentials, http

    class Request:
        def __init__(self, http):
            self.http = http

    mods = {
        "google": {}, "google.auth": {}, "google.oauth2": {}, "googleapiclient": {},
        "google.auth.exceptions": {"RefreshError": type("RefreshError", (Exception,), {}),
                                   "TransportError": TransportError},
        "google_auth_httplib2": {"AuthorizedHttp": AuthorizedHttp, "Request": Request},
        "google.oauth2.credentials": {"Credentials": creds},
        "googleapiclient.discovery": {"build": build},
    }
    for name, attrs in mods.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))


def test_oauth_refresh_network_failure_is_gmail_unreachable(monkeypatch, tmp_path):
    """SCHED-8: the token refresh can't reach oauth2.googleapis.com -> GMAIL_UNREACHABLE, not GMAIL_REAUTH."""
    used: list = []

    class Creds:
        valid = False

        token_uri = OAUTH_ENDPOINT

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            return cls()

        def refresh(self, request):
            used.append(request)
            raise TransportError("timed out")

    _fake_google(monkeypatch, Creds)
    from fetch.gmail import REQUEST_TIMEOUT_S, build_gmail

    with pytest.raises(GmailUnreachable):
        build_gmail(tmp_path / "token.json")
    assert used[0].http.timeout == REQUEST_TIMEOUT_S  # the refresh goes through the timed transport too


def test_https_connections_connect_in_5_s_then_read_in_20_s(monkeypatch):
    """SCHED-8: httplib2 has one timeout; the connection class uses 5 s for connect + TLS, 20 s afterwards."""
    import httplib2

    from fetch import gmail as g

    seen: list[float] = []

    class Sock:
        def settimeout(self, t):
            seen.append(("sock", t))

    def connect(self):
        seen.append(("connect", self.timeout))
        self.sock = Sock()

    monkeypatch.setattr(httplib2.HTTPSConnectionWithTimeout, "connect", connect)
    captured: dict = {}

    def request(self, uri, method, body, headers, redirections, connection_type):
        captured["type"] = connection_type
        conn = connection_type("gmail.googleapis.com", timeout=self.timeout)
        conn.connect()
        return "resp", b""

    monkeypatch.setattr(httplib2.Http, "request", request)
    http = g._http()
    assert http.timeout == g.REQUEST_TIMEOUT_S == 20.0
    http.request("https://gmail.googleapis.com/gmail/v1/users/me/profile")
    assert seen == [("connect", g.CONNECT_TIMEOUT_S), ("sock", 20.0)] and g.CONNECT_TIMEOUT_S == 5.0


@pytest.mark.parametrize("err", [HttpError(403, "userRateLimitExceeded"), HttpError(403, "rateLimitExceeded")])
def test_retry_403_rate_limit(err):
    svc = FakeGmail({"a": 1}, history_pages=[added("a")])
    svc.get_errors["a"] = [err, err]
    assert [m.gmail_id for m in gmail(svc, STATE).fetch()] == ["a"]
    assert svc.get_errors["a"] == []  # both failures were retried


@pytest.mark.parametrize("err", [TimeoutError("timed out"), ConnectionResetError(), TransportError("dns")])
def test_connection_error_is_retried_once(err):
    """SCHED-8: one retry, so a flaky connection still works but a dead network ends the run quickly."""
    svc = FakeGmail({"a": 1}, history_pages=[added("a")])
    svc.get_errors["a"] = [err]
    assert [m.gmail_id for m in gmail(svc, STATE).fetch()] == ["a"]
    svc = FakeGmail({"a": 1}, history_pages=[added("a")])
    svc.get_errors["a"] = [err, err, err]
    with pytest.raises(GmailUnreachable):
        gmail(svc, STATE).fetch()
    assert len(svc.get_errors["a"]) == 1  # two attempts, not five


def test_403_permission_error_is_not_retried():
    svc = FakeGmail({"a": 1}, history_pages=[added("a")])
    svc.get_errors["a"] = [HttpError(403, "insufficientPermissions")]
    svc.get_errors["a"].append(HttpError(403, "insufficientPermissions"))
    with pytest.raises(HttpError):  # systemic, not carried over: the run fails
        gmail(svc, STATE).fetch()
    assert len(svc.get_errors["a"]) == 1  # not retried


def test_http_400_drops_the_id(capsys):
    """A 400 means the id isn't a Gmail id (e.g. a fixture stem left in state): permanent, not carried over."""
    svc = FakeGmail({"b": 1}, history_pages=[added("b")])
    s = gmail(svc, {**STATE, "pending_ids": ["003-threat-he"]})
    svc.get_errors["003-threat-he"] = [HttpError(400, "invalidArgument")]
    assert [m.gmail_id for m in s.fetch()] == ["b"]
    assert s.next_state(["b"], [])["pending_ids"] == []
    assert "HTTP 400, id dropped id=003-threat-he" in capsys.readouterr().err


def test_fetch_byte_cap_carries_the_rest_over():
    svc = FakeGmail({"a": 3, "b": 2, "c": 1}, history_pages=[added("a", "b", "c")])
    s = GmailSource(svc, STATE, sleep=lambda s: None, max_fetch_bytes=1)  # each fake raw is > 1 byte
    got = s.fetch()
    assert len(got) == 1
    assert sorted(s.next_state([got[0].gmail_id], [])["pending_ids"]) == sorted({"a", "b", "c"} - {got[0].gmail_id})


def test_fixture_run_keeps_gmail_pending_ids(demo_dir):
    ids = sorted(p.stem for p in (demo_dir / "eml").glob("*.eml"))
    s = FixtureSource(demo_dir, {**STATE, "pending_ids": ["18c2f0a9b1e4d7c3", ids[0]]})
    got = [m.gmail_id for m in s.fetch()]
    st = s.next_state(got, [])
    assert st["pending_ids"] == ["18c2f0a9b1e4d7c3"]  # Gmail's carry-over survives; the fixture one was handled


def test_one_id_failing_persistently_is_carried_over(capsys):
    svc = FakeGmail({"a": 2, "b": 1}, history_pages=[added("b", "a")])
    svc.get_errors["a"] = [HttpError(500)] * 10
    s = gmail(svc, STATE)
    assert [m.gmail_id for m in s.fetch()] == ["b"]
    st = s.next_state(["b"], [])
    assert st["pending_ids"] == ["a"] and "a" not in st["seen_ids"]
    assert "messages.get failed, carried over id=a (HTTP 500)" in capsys.readouterr().err


def test_network_down_after_retries_fails_the_run():
    svc = FakeGmail({"a": 1}, history_pages=[added("a")])
    svc.get_errors["a"] = [ConnectionResetError()] * 10
    with pytest.raises(GmailUnreachable):
        gmail(svc, STATE).fetch()


def test_retry_429_and_5xx_then_succeed():
    svc = FakeGmail({"a": 1}, history_pages=[added("a")])
    svc.get_errors["a"] = [HttpError(429), HttpError(503)]
    sleeps: list[float] = []
    got = GmailSource(svc, STATE, sleep=sleeps.append).fetch()
    assert [m.gmail_id for m in got] == ["a"] and len(sleeps) == 2


def test_rate_limiter_waits_when_units_run_out():
    t = [0.0]
    sleeps: list[float] = []

    def sleep(s):
        sleeps.append(s)
        t[0] += s

    ids = [f"m{i}" for i in range(90)]  # 90 x 60 units > 5000 per minute
    svc = FakeGmail(dict.fromkeys(ids, 1), history_pages=[added(*ids)])
    GmailSource(svc, STATE, sleep=sleep, clock=lambda: t[0]).fetch()
    assert sleeps and sum(sleeps) <= 60


# ---------------------------------------------------------------- IN-2: the only modifying call


def test_mark_read_only_removes_unread():
    svc = FakeGmail({})
    gmail(svc, STATE).mark_read("abc")
    assert svc.ops("messages.modify") == [{"userId": "me", "id": "abc", "body": {"removeLabelIds": ["UNREAD"]}}]
    assert [op for op, _ in svc.calls] == ["messages.modify"]


def test_no_forbidden_gmail_calls_in_vm():
    """GATES.md IN-2 grep, as a test: nothing in vm/ (outside tests) trashes, deletes, sends, drafts or labels."""
    bad = re.compile(r"\.(trash|delete|batchDelete|batchModify|send|insert|import_|untrash)\(|drafts\(|labels\(\)")
    hits = []
    for f in _own_py():
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if bad.search(line):
                hits.append(f"{f.relative_to(VM)}:{n}: {line.strip()}")
    assert hits == []
    modify = [str(f.relative_to(VM)) for f in _own_py() if ".modify(" in f.read_text(encoding="utf-8")]
    assert modify == ["fetch/gmail.py"]


def _own_py():
    """vm/ sources, without tests and dot dirs (.venv)."""
    return [f for f in VM.rglob("*.py")
            if "tests" not in f.relative_to(VM).parts and not any(p.startswith(".") for p in f.relative_to(VM).parts)]


# ---------------------------------------------------------------- IN-8 fixture mode


def test_fixture_mode_builds_no_gmail_client(monkeypatch, demo_dir):
    def boom(*a, **k):
        raise AssertionError("Gmail client built in fixture mode")

    import fetch.gmail

    monkeypatch.setattr(fetch.gmail, "build_gmail", boom)
    before = set(sys.modules)
    s = make_source({"MAIL_SOURCE": "fixtures", "FIXTURES_DIR": str(demo_dir)}, None)
    assert isinstance(s, FixtureSource) and s.name == "fixtures"
    got = s.fetch()
    assert {m.gmail_id for m in got} == {p.stem for p in (demo_dir / "eml").glob("*.eml")}
    assert all(m.internal_date is None for m in got)
    s.mark_read(got[0].gmail_id)  # no-op
    assert not any(m.startswith(("googleapiclient", "google.oauth2")) for m in set(sys.modules) - before)


def test_fixture_mode_skips_seen_and_keeps_gmail_state(demo_dir):
    ids = sorted(p.stem for p in (demo_dir / "eml").glob("*.eml"))
    s = FixtureSource(demo_dir, {**STATE, "seen_ids": ids[:-1]})
    assert [m.gmail_id for m in s.fetch()] == [ids[-1]]
    st = s.next_state([ids[-1]], [])
    assert st["history_id"] == "7000" and st["last_internal_date"] == 1000
    assert set(st["seen_ids"]) == set(ids)


def test_gmail_is_default_source(monkeypatch):
    import fetch.gmail

    monkeypatch.setattr(fetch.gmail, "build_gmail", lambda p: FakeGmail({}))
    assert make_source({}, None).name == "gmail"


# ---------------------------------------------------------------- state file


def test_load_state(tmp_path):
    assert load_state(tmp_path / "none.json") is None
    p = tmp_path / "s.json"
    p.write_text(json.dumps(STATE))
    assert load_state(p) == STATE
    for bad in ("{", "[]", '{"seen_ids": "x"}', '{"history_id": [1]}', '{"last_internal_date": "x"}'):
        p.write_text(bad)
        with pytest.raises(StateError):
            load_state(p)


def test_seen_ids_capped(monkeypatch):
    monkeypatch.setattr(src, "MAX_SEEN_IDS", 3)
    st = src.merged_state({"seen_ids": ["a", "b", "c"]}, "1", 0, ["d", "e"], ["c"])
    assert st["seen_ids"] == ["b", "d", "e"] and st["pending_ids"] == ["c"]


@pytest.mark.parametrize("value", ["", "Gmail", "fixture", "fixtures\n"])
def test_make_source_rejects_unknown_values(value):
    from fetch.source import SourceError

    with pytest.raises(SourceError):
        make_source({"MAIL_SOURCE": value}, None)


@pytest.mark.parametrize("err", [TimeoutError("timed out"), ConnectionRefusedError()])
def test_oauth_refresh_socket_error_is_unreachable_not_reauth(monkeypatch, tmp_path, err):
    """Re-review: httplib2 re-raises socket timeouts and refused connects as plain OSError."""
    class Creds:
        valid = False

        token_uri = OAUTH_ENDPOINT

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            return cls()

        def refresh(self, request):
            raise err

    _fake_google(monkeypatch, Creds)
    from fetch.gmail import build_gmail

    with pytest.raises(GmailUnreachable):
        build_gmail(tmp_path / "token.json")


def test_unreadable_token_file_is_still_reauth(monkeypatch, tmp_path):
    class Creds:
        token_uri = OAUTH_ENDPOINT

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            raise FileNotFoundError(path)

    _fake_google(monkeypatch, Creds)
    from fetch.gmail import build_gmail

    with pytest.raises(GmailReauthError):
        build_gmail(tmp_path / "token.json")


@pytest.mark.parametrize("uri", [None, "", "https://evil.example/token", "http://oauth2.googleapis.com/token",
                                 "https://oauth2.googleapis.com.evil.example/token",
                                 "https://oauth2.googleapis.com:8443/token", "https://oauth2.googleapis.com/x"])
def test_token_uri_other_than_googles_is_reauth(monkeypatch, tmp_path, uri):
    """D117: a token file whose token_uri isn't Google's is refused before any refresh (secrets never sent)."""
    refreshed = []

    class Creds:
        valid = False
        token_uri = uri

        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            return cls()

        def refresh(self, request):
            refreshed.append(1)

    _fake_google(monkeypatch, Creds)
    from fetch.gmail import build_gmail

    with pytest.raises(GmailReauthError):
        build_gmail(tmp_path / "token.json")
    assert refreshed == []
