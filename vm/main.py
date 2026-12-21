"""Mail Sentinel VM entry point: `python -m main` from /app (CONTRACT §5).

Env: MAIL_SOURCE (gmail|fixtures), RUN_ID, OLLAMA_URL, TZ. Mounts per the kata-nerdctl skill:
/config, /state and the OAuth token read-only, /out rw (the only writable path), /fixtures ro in fixture mode.

Per mail, newest first: forensics -> attachments -> keyword/area rules (code) -> analysis while the ~8-minute
budget lasts -> files + rows (one commit) -> only then remove UNREAD (IN-2). Mails over the budget stay
pending_analysis and are carried over (IN-7). Every run ends with run_info, then state.json (ok runs only),
then DONE last, also on error, so the app can show it (CONTRACT §2).
"""

from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import sys
import time
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from analyze.config import load_operator_context, load_settings
from analyze.llm import AnalysisFailed, BudgetExhausted, OllamaUnavailable, analyze
from extract.attachments import ExtractDeadline, collect
from fetch.source import (
    STATE_FILE,
    GmailReauthError,
    GmailUnreachable,
    MailSource,
    SourceError,
    load_state,
    make_source,
)
from forensics.attribution import (
    UNKNOWN,
    attribute,
    body_texts,
    headers_text,
    parse_address,
    parse_date,
    week_start_of,
)
from forensics.fallback import fallback_texts
from forensics.model import Attribution, MailForAnalysis
from rules.injection import detect_injection
from rules.match import load_areas, load_keywords, match_areas, match_keywords
from runout.writer import (
    create_db,
    iso,
    reset_run_dir,
    valid_id,
    write_done,
    write_files,
    write_mail,
    write_run_info,
    write_state,
)
from sty.features import compute_style

OUT = Path(os.environ.get("OUT_DIR", "/out"))
CONFIG = Path(os.environ.get("CONFIG_DIR", "/config"))
STATE = Path(os.environ.get("STATE_FILE", str(STATE_FILE)))
ANALYZE_DEADLINE_S = 480.0  # IN-7: ~8 minutes, then the rest stays pending
EXTRACT_DEADLINE_S = 495.0  # attachment extraction stops here; a mail it cuts is carried over (IN-7)
WRITE_DEADLINE_S = 510.0  # past this, mails are carried over without rows (host kills at 540 s)
MIN_ANALYSIS_S = 60.0  # don't start an analysis that can't finish before the deadline


class RunTimeout(BaseException):
    """SIGTERM from the host's timeout. BaseException, so no broad `except Exception` can swallow it."""


class ConfigError(Exception):
    """people-context.json or areas.json is broken: the run fails (invariant 7); the mail is never `failed`."""


def operator_context(person_email: str):
    try:
        return load_operator_context(person_email, CONFIG)
    except (ValueError, OSError) as e:
        raise ConfigError(type(e).__name__) from e


def log(what: str, e: BaseException | None = None, gmail_id: str | None = None) -> None:
    """stderr goes to journald: exception type and mail id only, never messages or frames (mail text)."""
    print(f"mailvm: {what}" + (f" id={gmail_id}" if gmail_id else "") + (f" ({type(e).__name__})" if e else ""),
          file=sys.stderr)


def operator_tz() -> tzinfo | None:
    """The host's zone, passed as TZ. ZoneInfo works even if the image has no system zoneinfo (tzdata wheel)."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name or name.startswith("/"):
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        log("TZ does not resolve; using the process zone")
        return None


def now_local(tz: tzinfo | None = None) -> str:
    return iso(datetime.now(tz) if tz else datetime.now().astimezone())


def _on_term(signum, frame):  # pragma: no cover - signal path
    raise RunTimeout()


def run(clock=time.monotonic) -> int:
    t0 = clock()
    tz = operator_tz()
    run_id = os.environ.get("RUN_ID") or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    source_name = "fixtures" if os.environ.get("MAIL_SOURCE") == "fixtures" else "gmail"
    started = now_local(tz)
    prev_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, _on_term)
    conn: sqlite3.Connection | None = None
    result, code, message, model = "ok", None, None, None
    first_run, pending_count, state = False, 0, None
    try:
        try:
            reset_run_dir(OUT)
            conn = create_db(OUT)  # inside the try: a failure here is still an INTERNAL run with DONE (CONTRACT §2)
            settings = load_settings(CONFIG)
            model = settings.model
            keywords = load_keywords(CONFIG)
            areas = load_areas(CONFIG)
            operator_context("")  # parses people-context.json up front: a broken file fails here (invariant 7)
            prev_state = load_state(STATE)
            src = make_source(os.environ, prev_state)
            fetched = src.fetch()
            first_run = src.first_run
            res = process(conn, src, fetched, keywords=keywords, areas=areas, model=model,
                          distress_threshold=settings.distress_threshold, tz=tz, t0=t0, clock=clock,
                          carried=frozenset((prev_state or {}).get("pending_ids", [])))
            state = src.next_state(res.done_ids, res.pending_ids)
            pending_count = len(state["pending_ids"])
            if res.ollama_down:
                result, code, message = "error", "OLLAMA_DOWN", "Ollama unreachable; mails left pending_analysis"
        except GmailReauthError:
            result, code, message = "error", "GMAIL_REAUTH", "Gmail authorization expired: re-authorize Gmail"
        except GmailUnreachable:  # SCHED-8: DNS, connect or timeout to Gmail/OAuth after one retry
            result, code, message = "error", "GMAIL_UNREACHABLE", "Gmail or Google OAuth unreachable"
        except SourceError:  # IN-8: never guess the mailbox
            result, code, message = "error", "INTERNAL", "MAIL_SOURCE must be gmail or fixtures"
        except ConfigError:
            result, code, message = "error", "INTERNAL", "people-context.json or areas.json is invalid"
        except Exception as e:  # noqa: BLE001 - every failure still ends with run_info + DONE
            log("run failed", e)
            result, code, message = "error", "INTERNAL", f"{type(e).__name__}"[:200]
    except RunTimeout:  # outside the inner handlers, so a SIGTERM while one of them runs is caught too
        result, code, message = "error", "TIMEOUT", "run stopped by the host timeout"
    finally:
        # SIGTERM is ignored from here on, so run_info and DONE are always written; the host's SIGKILL
        # (timeout -k) stays the backstop.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        try:
            if conn is None:  # create_db failed: one attempt on a fresh file, so the app can still show the error
                for p in OUT.glob("run.sqlite*"):
                    p.unlink(missing_ok=True)
                conn = create_db(OUT)
            conn.rollback()
            write_run_info(conn, run_id=run_id, source=source_name, started_at=started, finished_at=now_local(tz),
                           result=result, error_code=code, error_message=message, model=model,
                           first_run=first_run, pending_count=pending_count)
        except Exception as e:  # noqa: BLE001 - no run_info: never promote state, but still write DONE
            log("run_info not written", e)
            result = "error"
        finally:
            if conn is not None:
                conn.close()
        if result == "ok" and state is not None:
            write_state(OUT, state)
    finally:
        write_done(OUT)  # always last (CONTRACT §2)
        signal.signal(signal.SIGTERM, prev_term)
    return 0


class Outcome:
    def __init__(self) -> None:
        self.done_ids: list[str] = []  # analyzed or failed: never fetched again
        self.pending_ids: list[str] = []  # carried over (IN-7)
        self.ollama_down = False
        self.budget_out = False  # analyze() hit the deadline: the rest stays pending (IN-7)
        self.gmail_down = False  # mark_read lost Gmail (SCHED-8): no more mark_read calls this run


def process(conn: sqlite3.Connection, src: MailSource, fetched, *, keywords: list[str], areas: list[dict],
            model: str, distress_threshold: int, tz: tzinfo | None, t0: float, clock=time.monotonic,
            carried: frozenset[str] = frozenset()) -> Outcome:
    out = Outcome()
    slowest = MIN_ANALYSIS_S
    for i in range(len(fetched)):  # newest first (IN-7)
        fm, fetched[i] = fetched[i], None  # drop the list's reference: each raw is freed once its mail is done
        if not valid_id(fm.gmail_id):  # never a path, a row or state; the id itself isn't logged
            log("mail id is not [A-Za-z0-9_-]{1,64}, skipped")
            continue
        if clock() - t0 > WRITE_DEADLINE_S:
            out.pending_ids.append(fm.gmail_id)
            continue
        try:
            attribution = attribute(fm.raw, fm.internal_date, tz=tz)
            # collect() measures on time.monotonic(): map the run's extraction deadline from our clock onto it
            # a mail carried over from the last run is never deferred again: a deadline cut then stores it
            atts = collect(fm.raw, deadline=time.monotonic() + EXTRACT_DEADLINE_S - (clock() - t0),
                           defer=fm.gmail_id not in carried)
            att_text = "\n".join(a.text for a in atts if a.text)
            # AN-8: rules, INJ and the model see the whole visible text, not only the innermost body
            bt = body_texts(fm.raw)
            # rules: every alternative undeduped plus the innermost body the operator reads and the disc gets
            rules_body = "\n\n".join([bt.rules, attribution.body_text])
            text = "\n".join([attribution.subject, rules_body, att_text])
            kw_hits = match_keywords(text, keywords)
            area_hits = match_areas(text, areas)
            names = "\n".join(dict.fromkeys(n for n in (attribution.display_name_hint, bt.from_name) if n))
            inj_hits = detect_injection(attribution.subject, names, rules_body, bt.hidden, bt.raw,
                                        att_text)  # INJ-1, code only
            visible = bt.visible or attribution.body_text
            mail = MailForAnalysis(gmail_id=fm.gmail_id, attribution=attribution, attachments=atts,
                                   internal_date=fm.internal_date, visible_text=visible)

            analysis, state, analyzed_at, style = None, "pending_analysis", None, None
            if not (out.ollama_down or out.budget_out) and clock() - t0 + slowest < ANALYZE_DEADLINE_S:
                started = clock()
                # analyze() measures its deadline on time.monotonic(); map the budget left on our clock onto it
                deadline = time.monotonic() + ANALYZE_DEADLINE_S - (started - t0)
                try:
                    analysis = analyze(mail, operator_context(attribution.person_email), config_dir=CONFIG,
                                       deadline=deadline)
                    state, analyzed_at = "analyzed", now_local(tz)
                    style = _style(attribution)
                except BudgetExhausted:  # IN-7: pending, not failed; must not reach the poison-mail handler
                    out.budget_out = True
                except AnalysisFailed:
                    state = "failed"
                except OllamaUnavailable:
                    out.ollama_down = True
                slowest = max(slowest, 1.5 * (clock() - started))

            raw_path, att_paths = write_files(OUT, fm.gmail_id, fm.raw, atts)
            write_mail(conn, gmail_id=fm.gmail_id, internal_date=fm.internal_date, attribution=attribution,
                       attachments=atts, raw_path=raw_path, attachment_paths=att_paths, analysis_state=state,
                       analysis=analysis, model=model if analysis else None, analyzed_at=analyzed_at,
                       style_features=style, keyword_hits=kw_hits, area_hits=area_hits,
                       distress_threshold=distress_threshold, injection_hits=inj_hits)
            conn.commit()
        except (GmailReauthError, ConfigError):
            raise
        except ExtractDeadline:  # the run ran out of extraction time for this mail: next run, no rows now
            conn.rollback()
            out.pending_ids.append(fm.gmail_id)
            continue
        except Exception as e:  # noqa: BLE001 - one bad mail must not sink the run, or hide: store it as failed
            conn.rollback()
            log("mail processing failed, stored as failed", e, fm.gmail_id)
            try:
                write_minimal(conn, fm, keywords=keywords, areas=areas, tz=tz, distress_threshold=distress_threshold)
                conn.commit()
                out.done_ids.append(fm.gmail_id)  # seen only once its row is stored
            except Exception as e2:  # noqa: BLE001 - no row at all: carry it over, never mark it seen
                conn.rollback()
                log("minimal row failed too", e2, fm.gmail_id)
                out.pending_ids.append(fm.gmail_id)
            continue

        if state == "pending_analysis":
            out.pending_ids.append(fm.gmail_id)
            continue
        out.done_ids.append(fm.gmail_id)
        if state == "analyzed" and not out.gmail_down:
            try:
                src.mark_read(fm.gmail_id)  # IN-2: only after the analysis is stored
            except GmailReauthError:
                raise
            except GmailUnreachable as e:  # stays UNREAD; don't spend ~45 s per mail on a dead network
                log("mark_read: Gmail unreachable, no more mark_read this run", e, fm.gmail_id)
                out.gmail_down = True
            except Exception as e:  # noqa: BLE001 - stays UNREAD in Gmail; nothing else depends on it
                log("mark_read failed", e, fm.gmail_id)
    return out


def _style(attribution: Attribution) -> str | None:
    """STY-1 features. An error here must not throw away a stored analysis (it would become a `failed` row)."""
    try:
        return json.dumps(compute_style(attribution.body_text, attribution.original_sent_at))
    except Exception as e:  # noqa: BLE001
        log("compute_style failed, style_features left empty", e)
        return None


def write_minimal(conn: sqlite3.Connection, fm, *, keywords: list[str], areas: list[dict], tz: tzinfo | None,
                  distress_threshold: int) -> None:
    """A mail that broke parsing: raw eml kept, top From if cheaply found, the subject and a bounded best-effort
    decoded body (forensics/fallback.py, no email package), analysis_state 'failed', and the keyword, area and
    injection rules still applied (IMP-3, AREA-2, INJ-1), so it is visible and can still warn."""
    raw = fm.raw
    m = re.search(rb"\r?\n\r?\n", raw[:1_000_000])
    head = raw[: m.start()] if m else raw[:1_000_000]
    fm_from = re.search(rb"(?im)^from:[^\r\n]{0,300}", head)
    person, name = parse_address(fm_from.group(0)[5:].decode("utf-8", "replace")) if fm_from else (UNKNOWN, None)
    # D4's fallbacks: Gmail internalDate, then the top Date header (fixture mode has no internalDate), then now
    date_source, when = "gmail_internal", None
    if fm.internal_date:
        when = datetime.fromtimestamp(fm.internal_date / 1000, UTC)
    else:
        fm_date = re.search(rb"(?im)^date:[^\r\n]{0,200}", head)
        when = parse_date(fm_date.group(0)[5:].decode("utf-8", "replace").strip(), tz) if fm_date else None
        date_source = "header" if when else "gmail_internal"
    when = when or datetime.now(UTC)
    local = when.astimezone(tz) if tz else when.astimezone()
    ft = fallback_texts(raw)
    text = "\n".join([ft.subject, ft.visible])
    attribution = Attribution(person_email=person, display_name_hint=name, via_account=None, method="direct",
                              original_sent_at=local, date_source=date_source, week_start=week_start_of(local),
                              subject=ft.subject, headers_text=headers_text(head), body_text=ft.visible)
    raw_path, _ = write_files(OUT, fm.gmail_id, raw, [])
    write_mail(conn, gmail_id=fm.gmail_id, internal_date=fm.internal_date, attribution=attribution, attachments=[],
               raw_path=raw_path, attachment_paths=[], analysis_state="failed", analysis=None, model=None,
               analyzed_at=None, style_features=None, keyword_hits=match_keywords(text, keywords),
               area_hits=match_areas(text, areas), distress_threshold=distress_threshold,
               injection_hits=detect_injection(ft.subject, name or "", ft.visible, ft.hidden, ft.raw, ""))


if __name__ == "__main__":
    sys.exit(run())
