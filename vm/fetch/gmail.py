"""Gmail source (PRD IN-1..7, IN-9; gmail-api skill).

The ONLY modifying call in the code base is mark_read(): messages.modify removing the UNREAD label, made by the
pipeline after that mail's analysis is stored (IN-2). Never trash, delete, send, draft, insert, import or labels.
"""

from __future__ import annotations

import base64
import random
import sys
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fetch.source import FetchedMail, GmailReauthError, GmailUnreachable, merged_state

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
MAX_FETCH = 100  # raw gets per run; the rest is carried over in pending_ids (IN-7)
MAX_FETCH_BYTES = 300_000_000  # raw bytes held per run in the 2 GB VM (Gmail takes 50 MB mails); rest carried over
FETCH_BUDGET_S = 180.0  # leave the rest of the 8-minute budget for analysis
UNITS_PER_MIN = 5000  # Gmail allows 6000 per user per minute
COST = {"getProfile": 1, "history.list": 2, "messages.list": 5, "messages.get": 60, "messages.modify": 5}
RETRIES = 4
RATE_LIMIT_REASONS = ("rateLimitExceeded", "userRateLimitExceeded")  # Gmail also rate-limits with HTTP 403
# SCHED-8: every Gmail and OAuth request gets a 5 s connect timeout and a 20 s socket timeout, and a connection
# error (DNS, connect, timeout) is retried once, then the run ends with GMAIL_UNREACHABLE (worst case ~45 s).
CONNECT_TIMEOUT_S = 5.0
REQUEST_TIMEOUT_S = 20.0
NET_RETRIES = 1


def _http() -> Any:
    """httplib2.Http whose HTTPS connections connect within CONNECT_TIMEOUT_S, then read with REQUEST_TIMEOUT_S.

    httplib2 has one timeout for connect and reads; this connection class swaps it around connect()."""
    import httplib2

    class _Conn(httplib2.HTTPSConnectionWithTimeout):
        def connect(self) -> None:
            self.timeout = CONNECT_TIMEOUT_S
            try:
                super().connect()
            finally:
                self.timeout = REQUEST_TIMEOUT_S
            if self.sock is not None:
                self.sock.settimeout(REQUEST_TIMEOUT_S)

    class _Http(httplib2.Http):
        def request(self, uri, method="GET", body=None, headers=None, redirections=httplib2.DEFAULT_MAX_REDIRECTS,
                    connection_type=None):
            if connection_type is None and str(uri).startswith("https:"):
                connection_type = _Conn
            return super().request(uri, method, body, headers, redirections, connection_type)

    return _Http(timeout=REQUEST_TIMEOUT_S)


OAUTH_ENDPOINT = "https://oauth2.googleapis.com/token"


def token_uri_ok(uri: object) -> bool:
    """Exactly Google's token endpoint, as host/gmail-auth.py writes it (D117)."""
    return uri == OAUTH_ENDPOINT


def build_gmail(token_path: Path) -> Any:
    """Gmail client from the read-only token; refreshed creds stay in memory only.

    The OAuth refresh and every API call go through one httplib2 transport with the SCHED-8 timeouts."""
    from google.auth.exceptions import RefreshError, TransportError
    from google.oauth2.credentials import Credentials
    from google_auth_httplib2 import AuthorizedHttp, Request
    from googleapiclient.discovery import build

    http = _http()
    try:
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except (OSError, ValueError) as e:  # missing, unreadable or malformed token file
        raise GmailReauthError(f"token unusable: {type(e).__name__}") from e
    if not token_uri_ok(getattr(creds, "token_uri", None)):
        # The refresh would POST the refresh token and client secret there. The VM has no DNS and only the
        # pinned Google hosts work, but a token file pointing elsewhere is refused outright (D117).
        raise GmailReauthError("token_uri not allowed")
    try:
        if not creds.valid:
            creds.refresh(Request(http))
    except RefreshError as e:
        raise GmailReauthError("refresh failed (invalid_grant)") from e
    except (TransportError, OSError) as e:  # DNS, connect or timeout to oauth2.googleapis.com (SCHED-8);
        # httplib2 re-raises socket timeouts and refused connects as plain OSError, not TransportError
        raise GmailUnreachable(f"oauth: {type(e).__name__}") from e
    # static_discovery: use the discovery doc bundled with google-api-python-client. The VM allowlist has no
    # www.googleapis.com, so fetching the doc at run time would fail (kata-nerdctl allowlist).
    return build("gmail", "v1", http=AuthorizedHttp(creds, http=http), cache_discovery=False, static_discovery=True)


def http_status(e: BaseException) -> int | None:
    resp = getattr(e, "resp", None)
    status = getattr(resp, "status", None) or getattr(e, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _rate_limited_403(e: BaseException) -> bool:
    """HttpError 403 whose reason is a rate limit (error_details or the JSON body), not a permission error."""
    if http_status(e) != 403:
        return False
    content = getattr(e, "content", b"")
    blob = repr(getattr(e, "error_details", "")) + (content.decode("utf-8", "replace")[:2000]
                                                    if isinstance(content, bytes) else str(content)[:2000])
    return any(r in blob for r in RATE_LIMIT_REASONS)


def _connection_error(e: BaseException) -> bool:
    """No HTTP status: socket errors and timeouts (OSError) or httplib2's own errors (ServerNotFoundError)."""
    if http_status(e) is not None:
        return False
    if isinstance(e, OSError) or any(c.__module__.startswith("httplib2") for c in type(e).__mro__):
        return True
    # google.auth's TransportError: the token refresh that AuthorizedHttp does mid-run couldn't connect
    return any(c.__name__ == "TransportError" and c.__module__.startswith("google.auth") for c in type(e).__mro__)


def _is_reauth(e: BaseException) -> bool:
    if http_status(e) == 401:
        return True
    return type(e).__name__ == "RefreshError" or "invalid_grant" in str(e)


class GmailSource:
    name = "gmail"

    def __init__(self, service: Any, state: dict | None, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 max_fetch: int = MAX_FETCH, fetch_budget_s: float = FETCH_BUDGET_S,
                 max_fetch_bytes: int = MAX_FETCH_BYTES) -> None:
        self.svc = service
        self.state = state
        self.sleep = sleep
        self.clock = clock
        self.wall = wall
        self.max_fetch = max_fetch
        self.max_fetch_bytes = max_fetch_bytes
        self.fetch_budget_s = fetch_budget_s
        self.first_run = False
        self.history_id: str | None = None
        self.last_internal_date = int((state or {}).get("last_internal_date", 0))
        self._max_internal = self.last_internal_date
        self.unfetched: list[str] = []  # ids over the fetch cap/budget: carried over without rows
        self._spent: deque[tuple[float, int]] = deque()

    # ------------------------------------------------------------ API plumbing

    def _call(self, op: str, request: Any) -> Any:
        """execute() with the per-minute unit limiter, GMAIL_REAUTH on 401/invalid_grant, backoff retries on
        429, 403 rate limits and 5xx, and one retry on a connection error (socket, timeout, DNS), after which
        GmailUnreachable ends the run (SCHED-8)."""
        cost = COST.get(op, 5)
        net_failures = 0
        for attempt in range(RETRIES + 1):
            self._throttle(cost)
            try:
                return request.execute()
            except Exception as e:  # noqa: BLE001 - classified below
                if _is_reauth(e):
                    raise GmailReauthError(str(e)[:200]) from e
                if _connection_error(e):
                    net_failures += 1
                    if net_failures > NET_RETRIES:
                        raise GmailUnreachable(f"{op}: {type(e).__name__}") from e
                status = http_status(e)
                retry = status in (429, 500, 502, 503, 504) or _rate_limited_403(e) or _connection_error(e)
                if retry and attempt < RETRIES:
                    self.sleep(min(30.0, 2**attempt) + random.uniform(0, 1))  # noqa: S311 - jitter
                    continue
                raise

    def _throttle(self, cost: int) -> None:
        now = self.clock()
        while self._spent and now - self._spent[0][0] >= 60:
            self._spent.popleft()
        used = sum(c for _, c in self._spent)
        if self._spent and used + cost > UNITS_PER_MIN:
            self.sleep(max(0.0, 60 - (now - self._spent[0][0])))
            self._spent.clear()
        self._spent.append((self.clock(), cost))

    def _users(self) -> Any:
        return self.svc.users()

    # ------------------------------------------------------------ sync

    def _profile_history_id(self) -> str:
        return str(self._call("getProfile", self._users().getProfile(userId="me"))["historyId"])

    def _history_ids(self, start: str) -> list[str]:
        """Message ids added to INBOX since start (oldest first). Raises the 404 HttpError for the fallback."""
        ids: list[str] = []
        token = None
        while True:
            kwargs: dict[str, Any] = {"userId": "me", "startHistoryId": start, "historyTypes": ["messageAdded"],
                                      "labelId": "INBOX"}
            if token:
                kwargs["pageToken"] = token
            resp = self._call("history.list", self._users().history().list(**kwargs))
            for h in resp.get("history", []):
                for added in h.get("messagesAdded", []):
                    m = added.get("message", {})
                    labels = m.get("labelIds")
                    if m.get("id") and (labels is None or "INBOX" in labels):
                        ids.append(str(m["id"]))
            if resp.get("historyId"):
                self.history_id = str(resp["historyId"])
            token = resp.get("nextPageToken")
            if not token:
                return list(dict.fromkeys(ids))

    def _list_since(self, after_ms: int) -> list[str]:
        """404 fallback: inbox mail newer than the last processed mail's time (newest first)."""
        ids: list[str] = []
        token = None
        q = f"in:inbox after:{max(0, after_ms // 1000 - 1)}"
        while len(ids) < 10 * self.max_fetch:
            kwargs: dict[str, Any] = {"userId": "me", "q": q, "maxResults": 100}
            if token:
                kwargs["pageToken"] = token
            resp = self._call("messages.list", self._users().messages().list(**kwargs))
            ids.extend(str(m["id"]) for m in resp.get("messages", []) if m.get("id"))
            token = resp.get("nextPageToken")
            if not token:
                break
        return list(dict.fromkeys(ids))

    def fetch(self) -> list[FetchedMail]:
        state = self.state
        if not state or not state.get("history_id"):
            # IN-4: the first run records where "now" is and fetches nothing.
            # last_internal_date = now, so a later 404 fallback never backfills older mail.
            self.first_run = True
            self.history_id = self._profile_history_id()
            self.last_internal_date = max(self.last_internal_date, int(self.wall() * 1000))
            return []
        seen = set(state.get("seen_ids", []))
        pending = [i for i in state.get("pending_ids", []) if i not in seen]
        self.history_id = str(state["history_id"])
        try:
            new = list(reversed(self._history_ids(self.history_id)))  # newest first
        except GmailReauthError:
            raise
        except Exception as e:
            if http_status(e) != 404:
                raise
            # History too old: take "now" first so nothing arriving during the listing is lost.
            self.history_id = self._profile_history_id()
            new = self._list_since(self.last_internal_date) if self.last_internal_date > 0 else []
        ids = [i for i in dict.fromkeys(new + pending) if i not in seen]
        return self._get_raw(ids)

    def _get_raw(self, ids: list[str]) -> list[FetchedMail]:
        out: list[FetchedMail] = []
        start, held = self.clock(), 0
        for n, mid in enumerate(ids):
            if n >= self.max_fetch or self.clock() - start > self.fetch_budget_s or held >= self.max_fetch_bytes:
                self.unfetched.extend(ids[n:])
                break
            try:
                msg = self._call("messages.get", self._users().messages().get(userId="me", id=mid, format="raw"))
            except GmailReauthError:
                raise
            except Exception as e:
                status = http_status(e)
                if status == 404:  # deleted since it arrived: nothing to keep
                    continue
                if status == 400:  # not a Gmail id (e.g. a fixture stem from a fixture run's state): permanent
                    print(f"mailvm: messages.get HTTP 400, id dropped id={mid}", file=sys.stderr)
                    continue
                if status is None or status < 500:
                    raise  # network down, 403, 429 after the retries: systemic, fail the run
                # one id keeps failing with 5xx: carry it over, don't block every later run
                print(f"mailvm: messages.get failed, carried over id={mid} (HTTP {status})", file=sys.stderr)
                self.unfetched.append(mid)
                continue
            raw = base64.urlsafe_b64decode(msg["raw"] + "=" * (-len(msg["raw"]) % 4))
            held += len(raw)
            internal = int(msg.get("internalDate", 0)) or None
            out.append(FetchedMail(gmail_id=mid, raw=raw, internal_date=internal))
            self._max_internal = max(self._max_internal, internal or 0)
        out.sort(key=lambda m: m.internal_date or 0, reverse=True)  # IN-7: newest first
        return out

    # ------------------------------------------------------------ the one modifying call (IN-2)

    def mark_read(self, gmail_id: str) -> None:
        body = {"removeLabelIds": ["UNREAD"]}
        self._call("messages.modify", self._users().messages().modify(userId="me", id=gmail_id, body=body))

    def next_state(self, analyzed_ids: list[str], pending_ids: list[str]) -> dict:
        last = max(self.last_internal_date, self._max_internal)
        return merged_state(self.state, self.history_id, last, analyzed_ids, list(pending_ids) + self.unfetched)
