//! Ingest of finished VM runs (APP-5, CONTRACT §2, §4, §6 "Ingest order").
//!
//! A run dir is ingested only once `DONE` exists, in one transaction per run. `run.sqlite` is
//! opened read-only and never before `DONE`. Everything in it is untrusted: relative paths are
//! checked so they stay inside the run dir.

use regex::Regex;
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde::Serialize;
use std::collections::HashSet;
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
    raw_path: PathBuf,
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
    path: PathBuf,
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

static GMAIL_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9_.-]{1,128}$").unwrap());
static SHA256: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[0-9a-f]{64}$").unwrap());

/// Joins an untrusted relative path onto the run dir. Only plain components are allowed, and
/// no existing component may be a symlink (a VM could point one at a host file).
fn safe_join(run_dir: &Path, rel: &str) -> Result<PathBuf, String> {
    let p = Path::new(rel);
    if rel.is_empty() || !p.components().all(|c| matches!(c, Component::Normal(_))) {
        return Err(format!("unsafe path in run.sqlite: {rel:?}"));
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
    Ok(cur)
}

fn is_regular_file(p: &Path) -> bool {
    std::fs::symlink_metadata(p).map(|m| m.file_type().is_file()).unwrap_or(false)
}

fn check(ok: bool, what: &str, v: &str) -> Result<(), String> {
    if ok {
        Ok(())
    } else {
        Err(format!("invalid {what} in run.sqlite: {:?}", v.chars().take(80).collect::<String>()))
    }
}

fn is_sunday(day: &str) -> bool {
    use chrono::Datelike;
    chrono::NaiveDate::parse_from_str(day, "%Y-%m-%d")
        .map(|d| day.len() == 10 && d.weekday() == chrono::Weekday::Sun)
        .unwrap_or(false)
}

/// The VM's CHECK constraints are not trusted: every enum, id and week is checked again here.
fn validate(d: &RunData) -> Result<(), String> {
    check(matches!(d.info.source.as_str(), "gmail" | "fixtures"), "source", &d.info.source)?;
    check(matches!(d.info.result.as_str(), "ok" | "error"), "result", &d.info.result)?;
    for m in &d.mails {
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
        check(m.person_email.len() <= 320 && !m.person_email.chars().any(char::is_control), "person_email", &m.person_email)?;
    }
    for a in &d.atts {
        check(GMAIL_ID.is_match(&a.mail), "attachment mail id", &a.mail)?;
        check(matches!(a.type_group.as_str(), "Image" | "Video" | "PDF" | "File"), "type_group", &a.type_group)?;
        check(
            matches!(a.text_status.as_str(), "read" | "not_read_too_large" | "not_read_type" | "error"),
            "text_status",
            &a.text_status,
        )?;
        check(a.idx >= 0 && a.size >= 0, "attachment idx/size", &a.idx.to_string())?;
        check(SHA256.is_match(&a.sha256), "sha256", &a.sha256)?;
    }
    for (email, _) in &d.people {
        check(email.len() <= 320 && !email.chars().any(char::is_control), "person email", email)?;
    }
    Ok(())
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

fn read_run(run_dir: &Path) -> Result<RunData, String> {
    let db_path = run_dir.join("run.sqlite");
    if !is_regular_file(&db_path) {
        return Err("run.sqlite is missing or not a regular file".into());
    }
    let r = Connection::open_with_flags(
        immutable_uri(&db_path),
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_URI | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .map_err(|e| format!("cannot open run.sqlite: {e}"))?;
    let q = |e: rusqlite::Error| format!("run.sqlite: {e}");
    r.set_db_config(rusqlite::config::DbConfig::SQLITE_DBCONFIG_DEFENSIVE, true).map_err(q)?;
    r.pragma_update(None, "trusted_schema", "OFF").map_err(q)?;
    // Every table we read must be a real table, not a view over SQL functions.
    let non_tables: i64 = r
        .query_row(
            "SELECT count(*) FROM sqlite_master WHERE type != 'table' AND type != 'index' AND type != 'trigger'",
            [],
            |x| x.get(0),
        )
        .map_err(q)?;
    if non_tables > 0 {
        return Err("run.sqlite contains views".into());
    }

    let info = r
        .query_row(
            "SELECT run_id, contract_version, source, result, error_code, error_message, first_run, pending_count
             FROM run_info LIMIT 1",
            [],
            |x| {
                Ok(RunInfo {
                    run_id: x.get(0)?,
                    contract_version: x.get(1)?,
                    source: x.get(2)?,
                    result: x.get(3)?,
                    error_code: x.get(4)?,
                    error_message: x.get(5)?,
                    first_run: x.get(6)?,
                    pending_count: x.get(7)?,
                })
            },
        )
        .map_err(q)?;

    let people = r
        .prepare("SELECT email, display_name_hint FROM person")
        .map_err(q)?
        .query_map([], |x| Ok((x.get::<_, String>(0)?.to_lowercase(), x.get(1)?)))
        .map_err(q)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(q)?;

    let mut mails = vec![];
    {
        let mut st = r
            .prepare(
                "SELECT gmail_id, person_email, via_account, attribution_method, original_sent_at, date_source,
                        week_start, internal_date, subject, raw_path, headers_text, body_text, analysis_state,
                        style_features FROM mail",
            )
            .map_err(q)?;
        let rows = st
            .query_map([], |x| {
                Ok((
                    x.get::<_, String>(0)?,
                    x.get::<_, String>(1)?,
                    x.get(2)?,
                    x.get(3)?,
                    x.get(4)?,
                    x.get(5)?,
                    x.get(6)?,
                    x.get(7)?,
                    x.get(8)?,
                    x.get::<_, String>(9)?,
                    x.get(10)?,
                    x.get(11)?,
                    x.get(12)?,
                    x.get(13)?,
                ))
            })
            .map_err(q)?;
        for row in rows {
            let row = row.map_err(q)?;
            mails.push(MailIn {
                gmail_id: row.0,
                person_email: row.1.to_lowercase(),
                via_account: row.2,
                attribution_method: row.3,
                original_sent_at: row.4,
                date_source: row.5,
                week_start: row.6,
                internal_date: row.7,
                subject: row.8,
                raw_path: safe_join(run_dir, &row.9)?,
                headers_text: row.10,
                body_text: row.11,
                analysis_state: row.12,
                style_features: row.13,
            });
        }
    }

    let mut atts = vec![];
    {
        let mut st = r
            .prepare(
                "SELECT mail_gmail_id, idx, original_name, mime_declared, mime_sniffed, type_group, size, sha256,
                        path, text_status FROM attachment ORDER BY mail_gmail_id, idx",
            )
            .map_err(q)?;
        let rows = st
            .query_map([], |x| {
                Ok((
                    x.get::<_, String>(0)?,
                    x.get(1)?,
                    x.get(2)?,
                    x.get(3)?,
                    x.get(4)?,
                    x.get(5)?,
                    x.get(6)?,
                    x.get(7)?,
                    x.get::<_, String>(8)?,
                    x.get(9)?,
                ))
            })
            .map_err(q)?;
        for row in rows {
            let row = row.map_err(q)?;
            atts.push(AttIn {
                mail: row.0,
                idx: row.1,
                original_name: row.2,
                mime_declared: row.3,
                mime_sniffed: row.4,
                type_group: row.5,
                size: row.6,
                sha256: row.7,
                path: safe_join(run_dir, &row.8)?,
                text_status: row.9,
            });
        }
    }

    let analyses = r
        .prepare(
            "SELECT mail_gmail_id, summary_he, urgency, urgency_reason_he, threat, threat_reason_he, distress,
                    distress_reason_he, model, analyzed_at FROM analysis",
        )
        .map_err(q)?
        .query_map([], |x| {
            Ok(AnaIn {
                mail: x.get(0)?,
                summary_he: x.get(1)?,
                urgency: x.get(2)?,
                urgency_reason_he: x.get(3)?,
                threat: x.get(4)?,
                threat_reason_he: x.get(5)?,
                distress: x.get(6)?,
                distress_reason_he: x.get(7)?,
                model: x.get(8)?,
                analyzed_at: x.get(9)?,
            })
        })
        .map_err(q)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(q)?;

    let keyword_hits = r
        .prepare("SELECT mail_gmail_id, keyword FROM keyword_hit")
        .map_err(q)?
        .query_map([], |x| Ok((x.get(0)?, x.get(1)?)))
        .map_err(q)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(q)?;

    let area_hits = r
        .prepare("SELECT mail_gmail_id, area_id, alias FROM area_hit")
        .map_err(q)?
        .query_map([], |x| Ok((x.get(0)?, x.get(1)?, x.get(2)?)))
        .map_err(q)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(q)?;

    let triggers = r
        .prepare("SELECT mail_gmail_id, type, score, keyword, reason_he FROM mail_trigger")
        .map_err(q)?
        .query_map([], |x| {
            Ok(TrigIn { mail: x.get(0)?, r#type: x.get(1)?, score: x.get(2)?, keyword: x.get(3)?, reason_he: x.get(4)? })
        })
        .map_err(q)?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(q)?;

    let data = RunData { info, people, mails, atts, analyses, keyword_hits, area_hits, triggers };
    validate(&data)?;
    Ok(data)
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

/// Ingests one finished run dir. Returns `Ok(None)` when it is not ready or already ingested.
pub fn ingest_run_dir(conn: &mut Connection, run_dir: &Path) -> Result<Option<Outcome>, String> {
    let run_id = run_dir.file_name().and_then(|n| n.to_str()).unwrap_or_default().to_string();
    let dir_ok = std::fs::symlink_metadata(run_dir).map(|m| m.file_type().is_dir()).unwrap_or(false);
    if !RUN_ID.is_match(&run_id) || !dir_ok || !is_regular_file(&run_dir.join("DONE")) {
        return Ok(None);
    }
    if already_ingested(conn, &run_id).map_err(|e| e.to_string())? {
        return Ok(None);
    }
    let data = match read_run(run_dir) {
        Ok(d) if d.info.run_id != run_id => Err(format!("run_info.run_id {:?} does not match the dir", d.info.run_id)),
        Ok(d) if d.info.contract_version != 1 => Err(format!("unsupported contract_version {}", d.info.contract_version)),
        other => other,
    };
    let data = match data {
        Ok(d) => d,
        Err(msg) => return invalid(conn, run_id, msg),
    };
    match write_run(conn, data) {
        Ok(o) => Ok(Some(o)),
        // The transaction was rolled back; record the run so it is shown, not retried forever.
        Err(err) => invalid(conn, run_id, format!("cannot store run: {err}")),
    }
}

fn invalid(conn: &Connection, run_id: String, msg: String) -> Result<Option<Outcome>, String> {
    log::error!("ingest {run_id}: {msg}");
    record_invalid(conn, &run_id, &msg).map_err(|e| e.to_string())?;
    Ok(Some(Outcome {
        run_id,
        result: "error".into(),
        error: Some(RunErrorEvent { code: "INVALID_RUN".into(), message: msg }),
        new: 0,
        new_important: 0,
        new_analyzed: 0,
    }))
}

fn write_run(conn: &mut Connection, d: RunData) -> rusqlite::Result<Outcome> {
    let now = now_iso();
    let mut tx = conn.transaction()?;
    let important_before: i64 = tx.query_row("SELECT count(*) FROM important", [], |r| r.get(0))?;

    // 1. run, people, mails, attachments, analyses, hits, triggers.
    tx.execute(
        "INSERT INTO run(run_id, ingested_at, source, result, error_code, error_message, pending_count, first_run)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        params![
            d.info.run_id,
            now,
            d.info.source,
            d.info.result,
            d.info.error_code,
            d.info.error_message,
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
                 style_features, ingested_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16)
             ON CONFLICT(gmail_id) DO UPDATE SET run_id = excluded.run_id, person_email = excluded.person_email,
                 via_account = excluded.via_account, attribution_method = excluded.attribution_method,
                 original_sent_at = excluded.original_sent_at, date_source = excluded.date_source,
                 week_start = excluded.week_start, internal_date = excluded.internal_date, subject = excluded.subject,
                 raw_path = excluded.raw_path, headers_text = excluded.headers_text, body_text = excluded.body_text,
                 analysis_state = excluded.analysis_state, style_features = excluded.style_features,
                 ingested_at = excluded.ingested_at",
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
                a.urgency.clamp(0, 10),
                a.urgency_reason_he,
                a.threat.clamp(0, 10),
                a.threat_reason_he,
                a.distress.clamp(0, 10),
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
        tx.execute(
            "INSERT OR IGNORE INTO area_hit(mail_gmail_id, area_id, alias) VALUES (?1, ?2, ?3)",
            params![mail, area, alias],
        )?;
    }
    for t in d.triggers.iter().filter(|t| written.contains(&t.mail)) {
        if !matches!(t.r#type.as_str(), "threat" | "urgency" | "keyword" | "distress") {
            continue;
        }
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
        match crate::incident::on_ingested(&sp) {
            Ok(()) => sp.commit()?,
            Err(err) => log::error!("incident::on_ingested failed: {err}"),
        }
    }

    // 4. Commit, then count the mails that got an `important` row in this ingest.
    let important_after: i64 = tx.query_row("SELECT count(*) FROM important", [], |r| r.get(0))?;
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
        new_important: (important_after - important_before).max(0),
        new_analyzed: new_analyzed.len(),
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

/// Everything that happens after a run is committed (CONTRACT §6 step 5).
fn after_commit(app: &AppHandle, ctx: &Ctx, conn: &Connection, out: &Outcome) {
    let _ = app.emit("mail://ingested", IngestedEvent { new: out.new, new_important: out.new_important });
    if let Some(err) = &out.error {
        let _ = app.emit("run://error", err.clone());
    }
    if out.new_important > 0 {
        ctx.warnings.trigger();
        crate::warn::notify(app, out.new_important);
        crate::push::spawn_push(app.clone(), Arc::clone(&ctx.db), Arc::clone(&ctx.last_push), out.new_important);
    }
    if let Err(err) = crate::vault::rebuild(conn) {
        log::warn!("vault::rebuild failed: {err}");
    }
}

#[derive(Clone)]
pub struct Ctx {
    pub db: Arc<Mutex<Connection>>,
    pub warnings: Arc<crate::warn::Warnings>,
    pub last_push: Arc<Mutex<Option<crate::push::PushResult>>>,
}

fn scan(app: &AppHandle, ctx: &Ctx) {
    let runs = crate::paths::runs_dir();
    let Ok(mut conn) = ctx.db.lock() else { return };
    for dir in pending_run_dirs(&conn, &runs) {
        match ingest_run_dir(&mut conn, &dir) {
            Ok(Some(out)) => {
                log::info!("ingested {} ({}): new={} important={}", out.run_id, out.result, out.new, out.new_important);
                after_commit(app, ctx, &conn, &out);
            }
            Ok(None) => {}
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
            loop {
                if !watching {
                    if let Some(w) = watcher.as_mut() {
                        watching = w.watch(&crate::paths::runs_dir(), RecursiveMode::Recursive).is_ok();
                    }
                }
                scan(&app, &ctx);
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
