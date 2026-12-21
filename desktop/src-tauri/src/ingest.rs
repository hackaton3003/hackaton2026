//! Ingest of finished VM runs (APP-5, CONTRACT §2, §4, §6 "Ingest order").
//!
//! A run dir is ingested only once `DONE` exists, in one transaction per run. `run.sqlite` is
//! opened read-only and never before `DONE`. Everything in it is untrusted. Each mail is
//! validated on its own: a bad mail (or a bad child row) is skipped and the rest of the run is
//! kept, so a crafted mail cannot hide a real one in the same run. File paths are never taken
//! from run.sqlite; they are built from the validated ids (`eml/<id>.eml`,
//! `attachments/<id>/<idx>`).

use regex::Regex;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde::Serialize;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, LazyLock, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter};

use crate::db::now_iso;

static RUN_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[0-9]{8}T[0-9]{6}Z$").unwrap());

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct IngestedEvent {
    pub new: i64,
    pub new_important: i64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct RunErrorEvent {
    pub code: String,
    pub message: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Outcome {
    pub run_id: String,
    pub result: String,
    pub error: Option<RunErrorEvent>,
    pub new: i64,
    pub new_important: i64,
    pub new_analyzed: usize,
    /// Mails or child rows dropped by validation (logged).
    pub skipped: usize,
}

/// Why a run could not be stored. Only `Invalid` is recorded as INVALID_RUN; a `Transient`
/// error (disk full, I/O, busy) leaves the run unrecorded, so the next scan retries it.
#[derive(Debug)]
pub enum Fail {
    Invalid(String),
    Transient(String),
}

fn read_fail(e: rusqlite::Error) -> Fail {
    use rusqlite::ErrorCode::*;
    match &e {
        rusqlite::Error::SqliteFailure(f, _)
            if matches!(f.code, DatabaseBusy | DatabaseLocked | SystemIoFailure | DiskFull | OutOfMemory) =>
        {
            Fail::Transient(format!("run.sqlite: {e}"))
        }
        _ => Fail::Invalid(format!("run.sqlite: {e}")),
    }
}

/// Errors writing app.sqlite: a constraint violation means the run's data is bad; anything
/// else (SQLITE_FULL, I/O, busy, ...) is ours and is retried.
fn write_fail(e: rusqlite::Error) -> Fail {
    match &e {
        rusqlite::Error::SqliteFailure(f, _)
            if matches!(f.code, rusqlite::ErrorCode::ConstraintViolation | rusqlite::ErrorCode::TooBig) =>
        {
            Fail::Invalid(format!("cannot store run: {e}"))
        }
        _ => Fail::Transient(format!("cannot store run: {e}")),
    }
}

struct RunInfo {
    run_id: String,
    contract_version: i64,
    source: String,
    result: String,
    error_code: Option<String>,
    error_message: Option<String>,
    first_run: i64,
    pending_count: i64,
}

struct MailIn {
    gmail_id: String,
    person_email: String,
    via_account: Option<String>,
    attribution_method: String,
    original_sent_at: String,
    date_source: String,
    week_start: String,
    internal_date: Option<i64>,
    subject: String,
    raw_path: PathBuf, // built from gmail_id in `validate`
    headers_text: String,
    body_text: String,
    analysis_state: String,
    style_features: Option<String>,
}

struct AttIn {
    mail: String,
    idx: i64,
    original_name: String,
    mime_declared: Option<String>,
    mime_sniffed: Option<String>,
    type_group: String,
    size: i64,
    sha256: String,
    path: PathBuf, // built from mail id and idx in `validate`
    text_status: String,
}

struct AnaIn {
    mail: String,
    summary_he: String,
    urgency: i64,
    urgency_reason_he: String,
    threat: i64,
    threat_reason_he: String,
    distress: i64,
    distress_reason_he: String,
    model: String,
    analyzed_at: String,
}

struct TrigIn {
    mail: String,
    r#type: String,
    score: Option<i64>,
    keyword: Option<String>,
    reason_he: Option<String>,
}

struct RunData {
    info: RunInfo,
    people: Vec<(String, Option<String>)>,
    mails: Vec<MailIn>,
    atts: Vec<AttIn>,
    analyses: Vec<AnaIn>,
    keyword_hits: Vec<(String, String)>,
    area_hits: Vec<(String, String, String)>,
    triggers: Vec<TrigIn>,
}

// Never starts with a dot, so "." and ".." can never become a path component.
static GMAIL_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$").unwrap());
static SHA256: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[0-9a-f]{64}$").unwrap());
/// A run of 10 minutes of mail is far below this; a bigger file is refused, not loaded.
const MAX_RUN_DB: u64 = 256 * 1024 * 1024;
/// A run that fails the same transient way this many times in a row is recorded invalid and
/// shown, instead of being retried forever.
const MAX_ATTEMPTS: u32 = 5;
/// ...and only once the first failure is at least this old, so a short disk or I/O problem
/// never drops a run for good.
const MIN_RETRY_SPAN: Duration = Duration::from_secs(10 * 60);

/// A failed run is tried again at most this often (a big run.sqlite is not re-read every scan).
const RETRY_BACKOFF: Duration = Duration::from_secs(60);

/// Failed attempts of one run: how many, when the first was, when the last was.
pub type Attempts = HashMap<String, (u32, std::time::Instant, std::time::Instant)>;

/// Whether a run that failed before may be tried again now.
fn may_retry(attempts: &Attempts, run_id: &str, now: std::time::Instant) -> bool {
    attempts.get(run_id).is_none_or(|e| now.duration_since(e.2) >= RETRY_BACKOFF)
}

fn give_up(attempts: &mut Attempts, run_id: &str, now: std::time::Instant) -> bool {
    let e = attempts.entry(run_id.to_string()).or_insert((0, now, now));
    e.0 += 1;
    e.2 = now;
    e.0 >= MAX_ATTEMPTS && now.duration_since(e.1) >= MIN_RETRY_SPAN
}

static AREA_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^a[0-9]+$").unwrap());

/// Text columns are read leniently: invalid UTF-8 (or a blob) in one mail's subject or body
/// must not fail the whole run.
fn txt(x: &rusqlite::Row, i: usize) -> rusqlite::Result<String> {
    use rusqlite::types::ValueRef;
    Ok(match x.get_ref(i)? {
        ValueRef::Text(b) | ValueRef::Blob(b) => String::from_utf8_lossy(b).into_owned(),
        ValueRef::Null => String::new(),
        ValueRef::Integer(n) => n.to_string(),
        ValueRef::Real(f) => f.to_string(),
    })
}

fn opt_txt(x: &rusqlite::Row, i: usize) -> rusqlite::Result<Option<String>> {
    Ok(match x.get_ref(i)? {
        rusqlite::types::ValueRef::Null => None,
        _ => Some(txt(x, i)?),
    })
}

/// Joins a relative path, built by us from validated ids, onto the run dir. No existing
/// component may be a symlink (a VM could point one at a host file), and the target must be a
/// regular file.
fn safe_file(run_dir: &Path, rel: &str) -> Result<PathBuf, String> {
    let p = Path::new(rel);
    if rel.is_empty() || !p.components().all(|c| matches!(c, Component::Normal(_))) {
        return Err(format!("unsafe path {rel:?}"));
    }
    let mut cur = run_dir.to_path_buf();
    for c in p.components() {
        cur.push(c);
        if let Ok(md) = std::fs::symlink_metadata(&cur) {
            if md.file_type().is_symlink() {
                return Err(format!("symlink in run dir: {rel:?}"));
            }
        }
    }
    if !is_regular_file(&cur) {
        return Err(format!("missing file {rel:?}"));
    }
    Ok(cur)
}

fn is_regular_file(p: &Path) -> bool {
    std::fs::symlink_metadata(p).map(|m| m.file_type().is_file()).unwrap_or(false)
}

fn check(ok: bool, what: &str, v: &str) -> Result<(), String> {
    if ok {
        Ok(())
    } else {
        Err(format!("invalid {what}: {:?}", v.chars().take(80).collect::<String>()))
    }
}

fn is_sunday(day: &str) -> bool {
    use chrono::Datelike;
    chrono::NaiveDate::parse_from_str(day, "%Y-%m-%d")
        .map(|d| day.len() == 10 && d.weekday() == chrono::Weekday::Sun)
        .unwrap_or(false)
}

/// Control and invisible format characters (bidi overrides, zero-width) are refused in the
/// address the operator names people by, so one address cannot pose as another (PER-3).
fn ok_email(e: &str) -> bool {
    !e.is_empty() && e.len() <= 320 && !e.chars().any(|c| c.is_control() || crate::people::is_format_char(c))
}

/// Invisible format characters (bidi controls, zero-width, BOM, soft hyphen; the same set the
/// name rules refuse) are stripped from short display fields and the model's Hebrew texts, so
/// they cannot reorder or hide the text around them.
fn strip_invisible(s: &str) -> String {
    s.chars().filter(|c| !crate::people::is_format_char(*c)).collect()
}

/// INJ-1/2: the injection families (CONTRACT §4). The reason shown is the app's own fixed text
/// for the family, never the run's `reason_he`, so no mail text can reach the tag.
pub const INJECTION_FAMILIES: [(&str, &str); 5] = [
    ("override", "הוראה לעקוף או להתעלם מהכללים"),
    ("score", "הוראה לגבי ציונים או חשיבות"),
    ("role", "התחזות להוראות מערכת או לתפקיד"),
    ("fence", "סימוני גבול או הקשר מזויפים"),
    ("hidden", "טקסט מוסתר או תווי היפוך כיוון"),
];

pub fn injection_reason(family: &str) -> Option<&'static str> {
    INJECTION_FAMILIES.iter().find(|(f, _)| *f == family).map(|(_, r)| *r)
}

fn check_mail(run_dir: &Path, m: &mut MailIn) -> Result<(), String> {
    check(GMAIL_ID.is_match(&m.gmail_id), "gmail_id", &m.gmail_id)?;
    check(
        matches!(m.attribution_method.as_str(), "attached" | "inline" | "autoforward" | "direct"),
        "attribution_method",
        &m.attribution_method,
    )?;
    check(matches!(m.date_source.as_str(), "header" | "gmail_internal"), "date_source", &m.date_source)?;
    check(
        matches!(m.analysis_state.as_str(), "analyzed" | "pending_analysis" | "failed"),
        "analysis_state",
        &m.analysis_state,
    )?;
    check(is_sunday(&m.week_start), "week_start", &m.week_start)?;
    check(ok_email(&m.person_email), "person_email", &m.person_email)?;
    m.raw_path = safe_file(run_dir, &format!("eml/{}.eml", m.gmail_id))?;
    m.subject = strip_invisible(&m.subject);
    Ok(())
}

fn check_att(run_dir: &Path, a: &mut AttIn) -> Result<(), String> {
    check(matches!(a.type_group.as_str(), "Image" | "Video" | "PDF" | "File"), "type_group", &a.type_group)?;
    check(
        matches!(a.text_status.as_str(), "read" | "not_read_too_large" | "not_read_type" | "error"),
        "text_status",
        &a.text_status,
    )?;
    check(a.idx >= 0 && a.size >= 0, "attachment idx/size", &a.idx.to_string())?;
    check(SHA256.is_match(&a.sha256), "sha256", &a.sha256)?;
    a.path = safe_file(run_dir, &format!("attachments/{}/{}", a.mail, a.idx))?;
    a.original_name = strip_invisible(&a.original_name);
    Ok(())
}

/// Run-level checks reject the whole run. Everything else is checked per mail: a bad mail is
/// dropped with all its child rows, a bad child row is dropped alone. The VM's CHECK
/// constraints are not trusted, so every enum, id and week is checked again here.
fn validate(run_dir: &Path, d: &mut RunData) -> Result<Vec<String>, String> {
    check(matches!(d.info.source.as_str(), "gmail" | "fixtures"), "source", &d.info.source)?;
    check(matches!(d.info.result.as_str(), "ok" | "error"), "result", &d.info.result)?;
    let mut skipped = vec![];

    d.people.retain(|(email, _)| ok_email(email));
    for (_, hint) in d.people.iter_mut() {
        *hint = hint.as_deref().map(strip_invisible);
    }

    let mut seen: HashSet<String> = HashSet::new();
    d.mails.retain_mut(|m| match check_mail(run_dir, m) {
        Ok(()) if seen.insert(m.gmail_id.clone()) => true,
        Ok(()) => {
            skipped.push(format!("mail {:?}: duplicate", m.gmail_id));
            false
        }
        Err(e) => {
            skipped.push(format!("mail {:?}: {e}", m.gmail_id.chars().take(80).collect::<String>()));
            false
        }
    });
    let ok = |id: &String| seen.contains(id);

    let mut att_keys: HashSet<(String, i64)> = HashSet::new();
    d.atts.retain_mut(|a| {
        if !ok(&a.mail) {
            return false; // child of a skipped mail
        }
        match check_att(run_dir, a) {
            Ok(()) if att_keys.insert((a.mail.clone(), a.idx)) => true,
            Ok(()) => false,
            Err(e) => {
                skipped.push(format!("attachment {:?}/{}: {e}", a.mail, a.idx));
                false
            }
        }
    });
    let mut ana_keys: HashSet<String> = HashSet::new();
    d.analyses.retain(|a| ok(&a.mail) && ana_keys.insert(a.mail.clone()));
    for (_, kw) in d.keyword_hits.iter_mut() {
        *kw = strip_invisible(kw);
    }
    d.keyword_hits.retain(|(m, kw)| ok(m) && !kw.is_empty() && kw.chars().count() <= 100);
    d.area_hits.retain(|(m, area, _)| ok(m) && AREA_ID.is_match(area));
    let mut inj_keys: HashSet<(String, String)> = HashSet::new();
    d.triggers.retain(|t| {
        ok(&t.mail)
            && match t.r#type.as_str() {
                "threat" | "urgency" | "keyword" | "distress" => true,
                // INJ: keyword is the family id; anything else is dropped.
                // One row per (mail, family).
                "injection" => match t.keyword.as_deref() {
                    Some(f) if injection_reason(f).is_some() => inj_keys.insert((t.mail.clone(), f.to_string())),
                    _ => false,
                },
                _ => false,
            }
    });
    for t in d.triggers.iter_mut() {
        if t.r#type == "injection" {
            t.score = None;
            t.reason_he = t.keyword.as_deref().and_then(injection_reason).map(str::to_string);
        } else {
            t.score = t.score.map(|v| v.clamp(0, 10));
            t.reason_he = t.reason_he.as_deref().map(strip_invisible);
            t.keyword = t.keyword.as_deref().map(strip_invisible);
        }
    }
    for a in d.analyses.iter_mut() {
        for f in [&mut a.summary_he, &mut a.urgency_reason_he, &mut a.threat_reason_he, &mut a.distress_reason_he] {
            *f = strip_invisible(f);
        }
    }
    Ok(skipped)
}

/// `file:` URI for an untrusted DB, opened immutable so SQLite never writes -wal/-shm files
/// into the VM's run dir.
fn immutable_uri(path: &Path) -> String {
    let mut out = String::from("file:");
    for b in path.to_string_lossy().bytes() {
        if b.is_ascii_alphanumeric() || b"/-_.~".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out + "?immutable=1"
}

fn read_run(run_dir: &Path) -> Result<RunData, Fail> {
    let db_path = run_dir.join("run.sqlite");
    if !is_regular_file(&db_path) {
        return Err(Fail::Invalid("run.sqlite is missing or not a regular file".into()));
    }
    let size = std::fs::symlink_metadata(&db_path).map(|m| m.len()).unwrap_or(0);
    if size > MAX_RUN_DB {
        return Err(Fail::Invalid(format!("run.sqlite is too large ({size} bytes)")));
    }
    let r = Connection::open_with_flags(
        immutable_uri(&db_path),
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_URI | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .map_err(read_fail)?;
    r.set_db_config(rusqlite::config::DbConfig::SQLITE_DBCONFIG_DEFENSIVE, true).map_err(read_fail)?;
    r.pragma_update(None, "trusted_schema", "OFF").map_err(read_fail)?;
    // Every table we read must be a real table, not a view over SQL functions.
    let non_tables: i64 = r
        .query_row(
            "SELECT count(*) FROM sqlite_master WHERE type != 'table' AND type != 'index' AND type != 'trigger'",
            [],
            |x| x.get(0),
        )
        .map_err(read_fail)?;
    if non_tables > 0 {
        return Err(Fail::Invalid("run.sqlite contains views".into()));
    }
    fn all<T>(r: &Connection, sql: &str, f: impl FnMut(&rusqlite::Row) -> rusqlite::Result<T>) -> Result<Vec<T>, Fail> {
        let mut st = r.prepare(sql).map_err(read_fail)?;
        let rows = st.query_map([], f).map_err(read_fail)?;
        rows.collect::<rusqlite::Result<Vec<_>>>().map_err(read_fail)
    }

    let info = r
        .query_row(
            "SELECT run_id, contract_version, source, result, error_code, error_message, first_run, pending_count
             FROM run_info LIMIT 1",
            [],
            |x| {
                Ok(RunInfo {
                    run_id: txt(x, 0)?,
                    contract_version: x.get(1)?,
                    source: txt(x, 2)?,
                    result: txt(x, 3)?,
                    error_code: opt_txt(x, 4)?,
                    error_message: opt_txt(x, 5)?,
                    first_run: x.get(6)?,
                    pending_count: x.get(7)?,
                })
            },
        )
        .map_err(read_fail)?;

    let people = all(&r, "SELECT email, display_name_hint FROM person", |x| Ok((txt(x, 0)?.to_lowercase(), opt_txt(x, 1)?)))?;

    let mails = all(
        &r,
        "SELECT gmail_id, person_email, via_account, attribution_method, original_sent_at, date_source,
                week_start, internal_date, subject, headers_text, body_text, analysis_state, style_features FROM mail",
        |x| {
            Ok(MailIn {
                gmail_id: txt(x, 0)?,
                person_email: txt(x, 1)?.to_lowercase(),
                via_account: opt_txt(x, 2)?,
                attribution_method: txt(x, 3)?,
                original_sent_at: txt(x, 4)?,
                date_source: txt(x, 5)?,
                week_start: txt(x, 6)?,
                internal_date: x.get(7)?, // a wrong type fails the run as invalid (schema), never None
                subject: txt(x, 8)?,
                raw_path: PathBuf::new(),
                headers_text: txt(x, 9)?,
                body_text: txt(x, 10)?,
                analysis_state: txt(x, 11)?,
                style_features: opt_txt(x, 12)?,
            })
        },
    )?;

    let atts = all(
        &r,
        "SELECT mail_gmail_id, idx, original_name, mime_declared, mime_sniffed, type_group, size, sha256, text_status
         FROM attachment ORDER BY mail_gmail_id, idx",
        |x| {
            Ok(AttIn {
                mail: txt(x, 0)?,
                idx: x.get::<_, Option<i64>>(1).unwrap_or(None).unwrap_or(-1),
                original_name: txt(x, 2)?,
                mime_declared: opt_txt(x, 3)?,
                mime_sniffed: opt_txt(x, 4)?,
                type_group: txt(x, 5)?,
                size: x.get::<_, Option<i64>>(6).unwrap_or(None).unwrap_or(-1),
                sha256: txt(x, 7)?,
                path: PathBuf::new(),
                text_status: txt(x, 8)?,
            })
        },
    )?;

    let score = |x: &rusqlite::Row, i: usize| x.get::<_, Option<i64>>(i).unwrap_or(None).unwrap_or(0).clamp(0, 10);
    let analyses = all(
        &r,
        "SELECT mail_gmail_id, summary_he, urgency, urgency_reason_he, threat, threat_reason_he, distress,
                distress_reason_he, model, analyzed_at FROM analysis",
        |x| {
            Ok(AnaIn {
                mail: txt(x, 0)?,
                summary_he: txt(x, 1)?,
                urgency: score(x, 2),
                urgency_reason_he: txt(x, 3)?,
                threat: score(x, 4),
                threat_reason_he: txt(x, 5)?,
                distress: score(x, 6),
                distress_reason_he: txt(x, 7)?,
                model: txt(x, 8)?,
                analyzed_at: txt(x, 9)?,
            })
        },
    )?;

    let keyword_hits = all(&r, "SELECT mail_gmail_id, keyword FROM keyword_hit", |x| Ok((txt(x, 0)?, txt(x, 1)?)))?;
    let area_hits =
        all(&r, "SELECT mail_gmail_id, area_id, alias FROM area_hit", |x| Ok((txt(x, 0)?, txt(x, 1)?, txt(x, 2)?)))?;
    let triggers = all(&r, "SELECT mail_gmail_id, type, score, keyword, reason_he FROM mail_trigger", |x| {
        Ok(TrigIn {
            mail: txt(x, 0)?,
            r#type: txt(x, 1)?,
            score: x.get::<_, Option<i64>>(2).unwrap_or(None),
            keyword: opt_txt(x, 3)?,
            reason_he: opt_txt(x, 4)?,
        })
    })?;

    Ok(RunData { info, people, mails, atts, analyses, keyword_hits, area_hits, triggers })
}

pub fn already_ingested(conn: &Connection, run_id: &str) -> rusqlite::Result<bool> {
    Ok(conn.query_row("SELECT 1 FROM run WHERE run_id = ?1", [run_id], |_| Ok(())).optional()?.is_some())
}

fn record_invalid(conn: &Connection, run_id: &str, message: &str) -> rusqlite::Result<()> {
    conn.execute(
        "INSERT OR IGNORE INTO run(run_id, ingested_at, source, result, error_code, error_message)
         VALUES (?1, ?2, 'unknown', 'error', 'INVALID_RUN', ?3)",
        params![run_id, now_iso(), message],
    )?;
    Ok(())
}

/// A run dir is ready when its name is a run id, it is a real dir and `DONE` is a regular file.
fn is_ready(run_dir: &Path) -> Option<String> {
    let run_id = run_dir.file_name().and_then(|n| n.to_str()).unwrap_or_default().to_string();
    let dir_ok = std::fs::symlink_metadata(run_dir).map(|m| m.file_type().is_dir()).unwrap_or(false);
    (RUN_ID.is_match(&run_id) && dir_ok && is_regular_file(&run_dir.join("DONE"))).then_some(run_id)
}

/// Reads and validates a run dir. Needs no app DB, so the caller holds no lock meanwhile.
fn load_run(run_dir: &Path, run_id: &str) -> Result<(RunData, Vec<String>), Fail> {
    let mut d = read_run(run_dir)?;
    if d.info.run_id != run_id {
        return Err(Fail::Invalid(format!("run_info.run_id {:?} does not match the dir", d.info.run_id)));
    }
    if d.info.contract_version != 1 {
        return Err(Fail::Invalid(format!("unsupported contract_version {}", d.info.contract_version)));
    }
    let skipped = validate(run_dir, &mut d).map_err(Fail::Invalid)?;
    Ok((d, skipped))
}

/// Stores a loaded run. An invalid run is recorded (shown, never retried); a transient error
/// returns `Err` and nothing is recorded, so the run is retried on the next scan.
/// With `give_up`, a transient error is recorded invalid too (the retries are used up).
fn store_run(
    conn: &mut Connection,
    run_id: String,
    loaded: Result<(RunData, Vec<String>), Fail>,
    give_up: bool,
) -> Result<Outcome, String> {
    let (data, skipped) = match loaded {
        Ok(x) => x,
        Err(Fail::Invalid(msg)) => return invalid(conn, run_id, msg),
        Err(Fail::Transient(msg)) if give_up => return invalid(conn, run_id, format!("{msg} (gave up after repeated attempts)")),
        Err(Fail::Transient(msg)) => return Err(format!("ingest {run_id} (will retry): {msg}")),
    };
    for s in &skipped {
        log::warn!("ingest {run_id}: skipped {s}");
    }
    match write_run(conn, data, &skipped) {
        Ok(o) => Ok(o),
        // The transaction was rolled back.
        Err(Fail::Invalid(msg)) => invalid(conn, run_id, msg),
        Err(Fail::Transient(msg)) if give_up => invalid(conn, run_id, format!("{msg} (gave up after repeated attempts)")),
        Err(Fail::Transient(msg)) => Err(format!("ingest {run_id} (will retry): {msg}")),
    }
}

/// Ingests one finished run dir. Returns `Ok(None)` when it is not ready or already ingested.
pub fn ingest_run_dir(conn: &mut Connection, run_dir: &Path) -> Result<Option<Outcome>, String> {
    let Some(run_id) = is_ready(run_dir) else { return Ok(None) };
    if already_ingested(conn, &run_id).map_err(|e| e.to_string())? {
        return Ok(None);
    }
    let loaded = load_run(run_dir, &run_id);
    store_run(conn, run_id, loaded, false).map(Some)
}

fn invalid(conn: &Connection, run_id: String, msg: String) -> Result<Outcome, String> {
    log::error!("ingest {run_id}: {msg}");
    record_invalid(conn, &run_id, &msg).map_err(|e| e.to_string())?;
    Ok(Outcome {
        run_id,
        result: "error".into(),
        error: Some(RunErrorEvent { code: "INVALID_RUN".into(), message: msg }),
        new: 0,
        new_important: 0,
        new_analyzed: 0,
        skipped: 0,
    })
}

/// Compares the important rows with the snapshot taken before the ingest (IMP-5b). Returns
/// the mails that are newly important: a new `important` row, or a handled mail that now has
/// a trigger type it did not have before (it is reopened: `handled_at` cleared).
fn apply_imp5b(conn: &Connection, before: &ImportantSnapshot) -> rusqlite::Result<i64> {
    let mut n = 0i64;
    for (id, (_, types)) in &important_snapshot(conn)? {
        match before.get(id) {
            None => n += 1,
            Some((true, old)) if !types.is_subset(old) => {
                conn.execute("UPDATE important SET handled_at = NULL WHERE mail_gmail_id = ?1", [id])?;
                n += 1;
            }
            Some(_) => {}
        }
    }
    Ok(n)
}

/// Per mail: whether it has an `important` row, whether it is handled, and its trigger types.
type ImportantSnapshot = HashMap<String, (bool, BTreeSet<String>)>;

fn important_snapshot(conn: &Connection) -> rusqlite::Result<ImportantSnapshot> {
    let mut st = conn.prepare(
        "SELECT i.mail_gmail_id, i.handled_at IS NOT NULL, t.type
         FROM important i LEFT JOIN important_trigger t ON t.mail_gmail_id = i.mail_gmail_id",
    )?;
    let mut out: ImportantSnapshot = HashMap::new();
    let rows = st.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, bool>(1)?, r.get::<_, Option<String>>(2)?)))?;
    for row in rows {
        let (id, handled, ty) = row?;
        let e = out.entry(id).or_insert_with(|| (handled, BTreeSet::new()));
        if let Some(ty) = ty {
            e.1.insert(ty);
        }
    }
    Ok(out)
}

fn write_run(conn: &mut Connection, d: RunData, skipped: &[String]) -> Result<Outcome, Fail> {
    write_tx(conn, d, skipped).map_err(write_fail)
}

/// Shown to the operator when validation dropped mails or rows from an otherwise good run.
pub const SKIPPED_CODE: &str = "SKIPPED_MAILS";

fn write_tx(conn: &mut Connection, d: RunData, skipped_rows: &[String]) -> rusqlite::Result<Outcome> {
    let skipped = skipped_rows.len();
    // A run whose own error fields are empty records what validation dropped, so it shows in
    // run status and is never only in the log.
    let (error_code, error_message) = match (&d.info.error_code, skipped) {
        (None, n) if n > 0 => {
            let mut msg = format!("{n} skipped: ");
            msg.push_str(&skipped_rows.iter().take(10).cloned().collect::<Vec<_>>().join("; "));
            (Some(SKIPPED_CODE.to_string()), Some(msg.chars().take(2000).collect::<String>()))
        }
        _ => (d.info.error_code.clone(), d.info.error_message.clone()),
    };
    let now = now_iso();
    let mut tx = conn.transaction()?;
    let before = important_snapshot(&tx)?;

    // 1. run, people, mails, attachments, analyses, hits, triggers.
    tx.execute(
        "INSERT INTO run(run_id, ingested_at, source, result, error_code, error_message, pending_count, first_run)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        params![
            d.info.run_id,
            now,
            d.info.source,
            d.info.result,
            error_code,
            error_message,
            d.info.pending_count,
            d.info.first_run
        ],
    )?;
    for (email, hint) in &d.people {
        tx.execute(
            "INSERT INTO person(email, display_name_hint, first_seen_at) VALUES (?1, ?2, ?3)
             ON CONFLICT(email) DO UPDATE SET display_name_hint = coalesce(excluded.display_name_hint, display_name_hint)",
            params![email, hint, now],
        )?;
    }

    let mut new = 0i64;
    let mut written: HashSet<String> = HashSet::new();
    let mut new_analyzed: Vec<String> = vec![];
    for m in &d.mails {
        let existing: Option<String> = tx
            .query_row("SELECT analysis_state FROM mail WHERE gmail_id = ?1", [&m.gmail_id], |r| r.get(0))
            .optional()?;
        // IN-7: the newer analyzed row wins; an analyzed mail is never downgraded.
        if existing.as_deref() == Some("analyzed") && m.analysis_state != "analyzed" {
            continue;
        }
        if existing.is_none() {
            new += 1;
        }
        if m.analysis_state == "analyzed" && existing.as_deref() != Some("analyzed") {
            new_analyzed.push(m.gmail_id.clone());
        }
        tx.execute(
            "INSERT OR IGNORE INTO person(email, first_seen_at) VALUES (?1, ?2)",
            params![m.person_email, now],
        )?;
        tx.execute(
            "INSERT INTO mail(gmail_id, run_id, person_email, via_account, attribution_method, original_sent_at,
                 date_source, week_start, internal_date, subject, raw_path, headers_text, body_text, analysis_state,
                 style_features, ingested_at, profile_area_id)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16,
                 (SELECT current_area_id FROM person WHERE email = ?3))
             ON CONFLICT(gmail_id) DO UPDATE SET run_id = excluded.run_id, person_email = excluded.person_email,
                 via_account = excluded.via_account, attribution_method = excluded.attribution_method,
                 original_sent_at = excluded.original_sent_at, date_source = excluded.date_source,
                 week_start = excluded.week_start, internal_date = excluded.internal_date, subject = excluded.subject,
                 raw_path = excluded.raw_path, headers_text = excluded.headers_text, body_text = excluded.body_text,
                 analysis_state = excluded.analysis_state, style_features = excluded.style_features
             -- ingested_at and profile_area_id are not updated: they keep the FIRST ingest's
             -- time (AREA-3 fixture-mode clamp) and the sender's area at arrival (AREA-2b,
             -- CONTRACT §6 Migration 003). A later pending -> analyzed upsert (IN-7) keeps both.",
            params![
                m.gmail_id,
                d.info.run_id,
                m.person_email,
                m.via_account,
                m.attribution_method,
                m.original_sent_at,
                m.date_source,
                m.week_start,
                m.internal_date,
                m.subject,
                m.raw_path.to_string_lossy(),
                m.headers_text,
                m.body_text,
                m.analysis_state,
                m.style_features,
                now
            ],
        )?;
        // Replace the VM-derived child rows. Style triggers belong to the app (D) and stay.
        for sql in [
            "DELETE FROM attachment WHERE mail_gmail_id = ?1",
            "DELETE FROM analysis WHERE mail_gmail_id = ?1",
            "DELETE FROM keyword_hit WHERE mail_gmail_id = ?1",
            "DELETE FROM area_hit WHERE mail_gmail_id = ?1",
            "DELETE FROM important_trigger WHERE mail_gmail_id = ?1 AND type != 'style'",
        ] {
            tx.execute(sql, [&m.gmail_id])?;
        }
        written.insert(m.gmail_id.clone());
    }

    for a in d.atts.iter().filter(|a| written.contains(&a.mail)) {
        tx.execute(
            "INSERT INTO attachment(mail_gmail_id, idx, original_name, mime_declared, mime_sniffed, type_group, size,
                 sha256, path, text_status) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
            params![
                a.mail,
                a.idx,
                a.original_name,
                a.mime_declared,
                a.mime_sniffed,
                a.type_group,
                a.size,
                a.sha256,
                a.path.to_string_lossy(),
                a.text_status
            ],
        )?;
    }
    for a in d.analyses.iter().filter(|a| written.contains(&a.mail)) {
        tx.execute(
            "INSERT INTO analysis(mail_gmail_id, summary_he, urgency, urgency_reason_he, threat, threat_reason_he,
                 distress, distress_reason_he, model, analyzed_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
            params![
                a.mail,
                a.summary_he,
                a.urgency,
                a.urgency_reason_he,
                a.threat,
                a.threat_reason_he,
                a.distress,
                a.distress_reason_he,
                a.model,
                a.analyzed_at
            ],
        )?;
    }
    for (mail, kw) in d.keyword_hits.iter().filter(|(m, _)| written.contains(m)) {
        tx.execute("INSERT OR IGNORE INTO keyword_hit(mail_gmail_id, keyword) VALUES (?1, ?2)", params![mail, kw])?;
    }
    for (mail, area, alias) in d.area_hits.iter().filter(|(m, _, _)| written.contains(m)) {
        // D: only hits on areas that exist now (a run can't plant hits for later areas).
        crate::area::insert_hit(&tx, mail, area, alias)?;
    }
    for t in d.triggers.iter().filter(|t| written.contains(&t.mail)) {
        tx.execute(
            "INSERT INTO important_trigger(mail_gmail_id, type, score, keyword, reason_he) VALUES (?1, ?2, ?3, ?4, ?5)",
            params![t.mail, t.r#type, t.score, t.keyword, t.reason_he],
        )?;
        tx.execute(
            "INSERT OR IGNORE INTO important(mail_gmail_id, first_triggered_at) VALUES (?1, ?2)",
            params![t.mail, now],
        )?;
    }

    // 2. STY (D) and 3. incidents (C). Each runs under its own savepoint: a failing hook only
    // loses its own changes and never blocks the ingest.
    {
        let sp = tx.savepoint()?;
        match crate::sty::on_ingested(&sp, &new_analyzed) {
            Ok(()) => sp.commit()?,
            Err(err) => log::error!("sty::on_ingested failed: {err}"),
        }
    }
    {
        let sp = tx.savepoint()?;
        match crate::incident::on_ingested(&sp, &written) {
            Ok(()) => sp.commit()?,
            Err(err) => log::error!("incident::on_ingested failed: {err}"),
        }
    }

    // 4. IMP-5b, after all hooks (so a style trigger from D's hook counts): a handled mail that
    // now has a trigger type it did not have before is reopened and counts as new important.
    // `new_important` = mails that got an `important` row in this ingest + reopened mails.
    let new_important = apply_imp5b(&tx, &before)?;
    tx.commit()?;

    let error = (d.info.result == "error").then(|| RunErrorEvent {
        code: d.info.error_code.clone().unwrap_or_else(|| "INTERNAL".into()),
        message: d.info.error_message.clone().unwrap_or_default(),
    });
    Ok(Outcome {
        run_id: d.info.run_id,
        result: d.info.result,
        error,
        new,
        new_important,
        new_analyzed: new_analyzed.len(),
        skipped,
    })
}

/// Finished, not yet ingested run dirs, oldest first.
pub fn pending_run_dirs(conn: &Connection, runs: &Path) -> Vec<PathBuf> {
    let Ok(rd) = std::fs::read_dir(runs) else { return vec![] };
    let mut dirs: Vec<PathBuf> = rd
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| {
            std::fs::symlink_metadata(p).map(|m| m.file_type().is_dir()).unwrap_or(false)
                && is_regular_file(&p.join("DONE"))
                && p.file_name().and_then(|n| n.to_str()).is_some_and(|n| RUN_ID.is_match(n))
        })
        .filter(|p| {
            let id = p.file_name().and_then(|n| n.to_str()).unwrap_or_default();
            !already_ingested(conn, id).unwrap_or(true)
        })
        .collect();
    dirs.sort();
    dirs
}

/// Everything that happens after a run is committed (CONTRACT §6 step 5). Called with the DB
/// lock released; the vault rebuild takes it on its own.
fn after_commit(app: &AppHandle, ctx: &Ctx, out: &Outcome) {
    let _ = app.emit("mail://ingested", IngestedEvent { new: out.new, new_important: out.new_important });
    if let Some(err) = &out.error {
        let _ = app.emit("run://error", err.clone());
    } else if out.skipped > 0 {
        let _ = app.emit(
            "run://error",
            RunErrorEvent { code: SKIPPED_CODE.into(), message: format!("{} skipped", out.skipped) },
        );
    }
    if out.new_important > 0 {
        ctx.warnings.trigger();
        crate::warn::notify(app, out.new_important);
        crate::push::spawn_push(app.clone(), Arc::clone(&ctx.db), Arc::clone(&ctx.last_push), out.new_important);
    }
    let Ok(conn) = ctx.db.lock() else { return };
    if let Err(err) = crate::vault::rebuild(&conn) {
        log::warn!("vault::rebuild failed: {err}");
    }
}

#[derive(Clone)]
pub struct Ctx {
    pub db: Arc<Mutex<Connection>>,
    pub warnings: Arc<crate::warn::Warnings>,
    pub last_push: Arc<Mutex<Option<crate::push::PushResult>>>,
}

/// Ingests every pending run. The DB lock is taken per step and never held while reading
/// run.sqlite or during `after_commit`, so the UI's commands are not blocked by a long run.
fn scan(app: &AppHandle, ctx: &Ctx, attempts: &mut Attempts) {
    let runs = crate::paths::runs_dir();
    let dirs = match ctx.db.lock() {
        Ok(conn) => pending_run_dirs(&conn, &runs),
        Err(_) => return,
    };
    for dir in dirs {
        let Some(run_id) = is_ready(&dir) else { continue };
        if !may_retry(attempts, &run_id, std::time::Instant::now()) {
            continue;
        }
        let loaded = load_run(&dir, &run_id);
        let res = {
            let Ok(mut conn) = ctx.db.lock() else { return };
            match already_ingested(&conn, &run_id) {
                Ok(true) => continue,
                Ok(false) => {
                    // Counted before the attempt; cleared again on success below.
                    let last_try = give_up(attempts, &run_id, std::time::Instant::now());
                    store_run(&mut conn, run_id, loaded, last_try)
                }
                Err(e) => Err(e.to_string()),
            }
        };
        match res {
            Ok(out) => {
                attempts.remove(&out.run_id);
                log::info!(
                    "ingested {} ({}): new={} important={} skipped={}",
                    out.run_id,
                    out.result,
                    out.new,
                    out.new_important,
                    out.skipped
                );
                after_commit(app, ctx, &out);
            }
            Err(err) => log::error!("{err}"),
        }
    }
}

/// Watches `$DATA/runs/` and ingests every finished run (APP-5). A periodic rescan backs up the
/// file watcher, so a missed event only delays an ingest by a few seconds.
pub fn start_watcher(app: AppHandle, ctx: Ctx) {
    use notify::{RecursiveMode, Watcher};
    std::thread::Builder::new()
        .name("ingest".into())
        .spawn(move || {
            let (tx, rx) = std::sync::mpsc::channel();
            let mut watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
                if res.is_ok() {
                    let _ = tx.send(());
                }
            })
            .ok();
            let mut watching = false;
            let mut attempts: Attempts = HashMap::new();
            loop {
                if !watching {
                    if let Some(w) = watcher.as_mut() {
                        watching = w.watch(&crate::paths::runs_dir(), RecursiveMode::Recursive).is_ok();
                    }
                }
                scan(&app, &ctx, &mut attempts);
                // Wait for an fs event (or 15 s), then let the burst of events settle.
                if rx.recv_timeout(Duration::from_secs(15)).is_ok() {
                    std::thread::sleep(Duration::from_millis(400));
                    while rx.try_recv().is_ok() {}
                }
            }
        })
        .expect("spawn ingest thread");
}

#[cfg(test)]
pub mod tests;
