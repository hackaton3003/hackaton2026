"""Run directory writer (CONTRACT §2, §4).

Order: per mail, eml + attachment files, then its run.sqlite rows (one commit per mail); at the end run_info,
close run.sqlite, then state.json, then DONE last. Paths in the DB are relative to the run dir.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from rules.injection import REASON_HE as INJ_REASON_HE
from runout.schema import DDL

if TYPE_CHECKING:
    from analyze.llm import Analysis
    from forensics.model import AttachmentInfo, Attribution

THREAT_MIN = 5  # IMP-1, fixed
URGENCY_MIN = 7  # IMP-1, fixed
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # Gmail ids are hex; fixture ids are file stems (PR #5 review)


def reset_run_dir(out: Path) -> None:
    """Remove what an earlier attempt in this run dir left behind, before anything is written: a stale DONE
    would let the app ingest a half-written run, a stale state.json would be promoted by an error run, and a
    leftover run.sqlite (or its journal) would make the DDL fail or mix two runs' rows (CONTRACT §2)."""
    for p in [out / "DONE", out / "state.json", *out.glob("run.sqlite*")]:
        p.unlink(missing_ok=True)


def create_db(out: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(out / "run.sqlite")
    conn.execute("PRAGMA foreign_keys=ON")  # every row must point at its mail/person (CONTRACT §4 REFERENCES)
    conn.executescript(DDL)
    return conn


def valid_id(gmail_id: object) -> bool:
    return isinstance(gmail_id, str) and _SAFE_ID.match(gmail_id) is not None


def safe_id(gmail_id: str) -> str:
    """Only `^[A-Za-z0-9_-]{1,64}$` may become a path (eml/<id>.eml, attachments/<id>/)."""
    if not valid_id(gmail_id):
        raise ValueError("unsafe mail id")
    return gmail_id


@dataclass
class Trigger:
    type: str
    score: int | None = None
    keyword: str | None = None
    reason_he: str | None = None


def triggers(analysis: Analysis | None, keyword_hits: list[str], distress_threshold: int,
             injection_hits: list[str] = ()) -> list[Trigger]:
    """IMP-1 + IMP-1b + INJ-2, computed in code: threat >= 5, urgency >= 7, one per keyword, distress >= threshold,
    one `injection` per family (keyword = family id, score NULL, the family's fixed Hebrew reason, never mail text)."""
    out: list[Trigger] = []
    if analysis is not None:
        if analysis.threat >= THREAT_MIN:
            out.append(Trigger("threat", analysis.threat, None, analysis.threat_reason_he))
        if analysis.urgency >= URGENCY_MIN:
            out.append(Trigger("urgency", analysis.urgency, None, analysis.urgency_reason_he))
    out.extend(Trigger("keyword", None, kw, None) for kw in keyword_hits)
    if analysis is not None and analysis.distress >= distress_threshold:
        out.append(Trigger("distress", analysis.distress, None, analysis.distress_reason_he))
    out.extend(Trigger("injection", None, fam, INJ_REASON_HE[fam]) for fam in injection_hits)
    return out


def write_files(out: Path, gmail_id: str, raw: bytes, attachments: list[AttachmentInfo]) -> tuple[str, list[str]]:
    """eml/<id>.eml byte for byte and attachments/<id>/<idx>; returns the relative paths."""
    gid = safe_id(gmail_id)
    eml_rel = f"eml/{gid}.eml"
    _write(out / eml_rel, raw)
    paths = []
    for a in attachments:
        rel = f"attachments/{gid}/{int(a.idx)}"
        _write(out / rel, a.data)
        paths.append(rel)
    return eml_rel, paths


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def write_mail(
    conn: sqlite3.Connection,
    *,
    gmail_id: str,
    internal_date: int | None,
    attribution: Attribution,
    attachments: list[AttachmentInfo],
    raw_path: str,
    attachment_paths: list[str],
    analysis_state: str,
    analysis: Analysis | None,
    model: str | None,
    analyzed_at: str | None,
    style_features: str | None,
    keyword_hits: list[str],
    area_hits: list[tuple[str, str]],
    distress_threshold: int,
    injection_hits: list[str] = (),
) -> None:
    """All CONTRACT §4 rows of one mail, in one transaction (the caller commits)."""
    a = attribution
    hint = (a.display_name_hint or None) and a.display_name_hint[:200]
    conn.execute("INSERT OR IGNORE INTO person (email, display_name_hint) VALUES (?, ?)", (a.person_email, hint))
    if hint:
        conn.execute("UPDATE person SET display_name_hint = ? WHERE email = ? AND display_name_hint IS NULL",
                     (hint, a.person_email))
    conn.execute(
        "INSERT INTO mail (gmail_id, person_email, via_account, attribution_method, original_sent_at, date_source,"
        " week_start, internal_date, subject, raw_path, headers_text, body_text, analysis_state, style_features)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            gmail_id, a.person_email, a.via_account, a.method, iso(a.original_sent_at), a.date_source,
            a.week_start.isoformat(), internal_date, a.subject, raw_path, a.headers_text, a.body_text,
            analysis_state, style_features,
        ),
    )
    for att, path in zip(attachments, attachment_paths, strict=True):
        conn.execute(
            "INSERT INTO attachment (mail_gmail_id, idx, original_name, mime_declared, mime_sniffed, type_group, size,"
            " sha256, path, text_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gmail_id, att.idx, att.original_name, att.mime_declared, att.mime_sniffed, att.type_group, att.size,
             att.sha256, path, att.text_status),
        )
    if analysis is not None:
        conn.execute(
            "INSERT INTO analysis (mail_gmail_id, summary_he, urgency, urgency_reason_he, threat, threat_reason_he,"
            " distress, distress_reason_he, model, analyzed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (gmail_id, analysis.summary_he, analysis.urgency, analysis.urgency_reason_he, analysis.threat,
             analysis.threat_reason_he, analysis.distress, analysis.distress_reason_he, model, analyzed_at),
        )
    conn.executemany("INSERT OR IGNORE INTO keyword_hit (mail_gmail_id, keyword) VALUES (?, ?)",
                     [(gmail_id, kw) for kw in keyword_hits])
    conn.executemany("INSERT OR IGNORE INTO area_hit (mail_gmail_id, area_id, alias) VALUES (?, ?, ?)",
                     [(gmail_id, area_id, alias) for area_id, alias in area_hits])
    conn.executemany(
        "INSERT INTO mail_trigger (mail_gmail_id, type, score, keyword, reason_he) VALUES (?, ?, ?, ?, ?)",
        [(gmail_id, t.type, t.score, t.keyword, t.reason_he)
         for t in triggers(analysis, keyword_hits, distress_threshold, injection_hits)],
    )


def write_run_info(conn: sqlite3.Connection, *, run_id: str, source: str, started_at: str, finished_at: str,
                   result: str, error_code: str | None = None, error_message: str | None = None,
                   model: str | None = None, first_run: bool = False, pending_count: int = 0) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO run_info (run_id, source, started_at, finished_at, result, error_code, error_message,"
        " model, first_run, pending_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, source, started_at, finished_at, result, error_code, error_message, model, int(first_run),
         pending_count),
    )
    conn.commit()


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def write_state(out: Path, state: dict) -> None:
    tmp = out / "state.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out / "state.json")


def write_done(out: Path) -> None:
    """Empty DONE file, always the very last write of a run."""
    (out / "DONE").touch()
