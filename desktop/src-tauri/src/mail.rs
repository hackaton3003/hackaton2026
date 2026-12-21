//! Inbox, mail detail and the Important view (APP-1, APP-2, IMP-6, IMP-7).
//! The webview gets text and metadata only: no file paths, no raw HTML.

use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use tauri::State;

use crate::state::{e, AppState};

pub const PAGE_SIZE: i64 = 50;

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Trigger {
    pub r#type: String,
    pub score: Option<i64>,
    pub keyword: Option<String>,
    pub reason_he: Option<String>,
    pub signals_json: Option<String>,
}

#[derive(Debug, Clone, Serialize)]
pub struct MailRow {
    pub gmail_id: String,
    pub person_email: String,
    pub person_name: Option<String>,
    pub subject: String,
    pub original_sent_at: String,
    pub week_start: String,
    pub analysis_state: String,
    pub summary_he: Option<String>,
    pub important: bool,
    pub first_triggered_at: Option<String>,
    pub handled_at: Option<String>,
    pub triggers: Vec<Trigger>,
    pub burned: bool,
    pub attachment_count: i64,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct MailFilter {
    pub person_email: Option<String>,
    pub important_only: Option<bool>,
    pub query: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct MailPage {
    pub items: Vec<MailRow>,
    pub total: i64,
    pub page: i64,
    pub page_size: i64,
}

#[derive(Debug, Serialize)]
pub struct AnalysisOut {
    pub summary_he: String,
    pub urgency: i64,
    pub urgency_reason_he: String,
    pub threat: i64,
    pub threat_reason_he: String,
    pub distress: i64,
    pub distress_reason_he: String,
    pub model: String,
    pub analyzed_at: String,
}

#[derive(Debug, Serialize)]
pub struct AttachmentMeta {
    pub idx: i64,
    pub original_name: String,
    pub mime_declared: Option<String>,
    pub mime_sniffed: Option<String>,
    pub type_group: String,
    pub size: i64,
    pub text_status: String,
}

#[derive(Debug, Serialize)]
pub struct MailDetail {
    pub row: MailRow,
    pub via_account: Option<String>,
    pub attribution_method: String,
    pub date_source: String,
    pub body_text: String,
    pub analysis: Option<AnalysisOut>,
    pub keyword_hits: Vec<String>,
    pub attachments: Vec<AttachmentMeta>,
}

const ROW_SELECT: &str = "
SELECT m.gmail_id, m.person_email, p.name, m.subject, m.original_sent_at, m.week_start,
       m.analysis_state, a.summary_he,
       i.mail_gmail_id IS NOT NULL, i.first_triggered_at, i.handled_at,
       EXISTS (SELECT 1 FROM disc_mail dm JOIN disc d ON d.id = dm.disc_id
               WHERE dm.mail_gmail_id = m.gmail_id AND d.status = 'ok'),
       (SELECT count(*) FROM attachment t WHERE t.mail_gmail_id = m.gmail_id)
FROM mail m
JOIN person p ON p.email = m.person_email
LEFT JOIN analysis a ON a.mail_gmail_id = m.gmail_id
LEFT JOIN important i ON i.mail_gmail_id = m.gmail_id";

fn map_row(r: &Row) -> rusqlite::Result<MailRow> {
    Ok(MailRow {
        gmail_id: r.get(0)?,
        person_email: r.get(1)?,
        person_name: r.get(2)?,
        subject: r.get(3)?,
        original_sent_at: r.get(4)?,
        week_start: r.get(5)?,
        analysis_state: r.get(6)?,
        summary_he: r.get(7)?,
        important: r.get(8)?,
        first_triggered_at: r.get(9)?,
        handled_at: r.get(10)?,
        burned: r.get(11)?,
        attachment_count: r.get(12)?,
        triggers: vec![],
    })
}

pub fn triggers_for(conn: &Connection, gmail_id: &str) -> rusqlite::Result<Vec<Trigger>> {
    let mut st = conn.prepare_cached(
        "SELECT type, score, keyword, reason_he, signals_json FROM important_trigger
         WHERE mail_gmail_id = ?1
         ORDER BY CASE type WHEN 'threat' THEN 0 WHEN 'injection' THEN 1 WHEN 'distress' THEN 2
                  WHEN 'style' THEN 3 WHEN 'urgency' THEN 4 ELSE 5 END, keyword",
    )?;
    let rows = st.query_map([gmail_id], |r| {
        Ok(Trigger {
            r#type: r.get(0)?,
            score: r.get(1)?,
            keyword: r.get(2)?,
            reason_he: r.get(3)?,
            signals_json: r.get(4)?,
        })
    })?;
    rows.collect()
}

fn with_triggers(conn: &Connection, mut rows: Vec<MailRow>) -> rusqlite::Result<Vec<MailRow>> {
    for row in rows.iter_mut() {
        if row.important {
            row.triggers = triggers_for(conn, &row.gmail_id)?;
        }
    }
    Ok(rows)
}

fn like_pattern(q: &str) -> String {
    let escaped = q.replace('\\', "\\\\").replace('%', "\\%").replace('_', "\\_");
    format!("%{escaped}%")
}

pub fn query_mails(conn: &Connection, page: i64, filter: &MailFilter) -> rusqlite::Result<MailPage> {
    let page = page.max(0);
    let mut where_sql = String::from(" WHERE 1=1");
    let mut args: Vec<String> = vec![];
    if let Some(p) = filter.person_email.as_ref().filter(|s| !s.is_empty()) {
        args.push(p.to_lowercase());
        where_sql += &format!(" AND m.person_email = ?{}", args.len());
    }
    if filter.important_only.unwrap_or(false) {
        where_sql += " AND i.mail_gmail_id IS NOT NULL";
    }
    if let Some(q) = filter.query.as_ref().map(|s| s.trim()).filter(|s| !s.is_empty()) {
        args.push(like_pattern(q));
        let n = args.len();
        where_sql += &format!(
            " AND (m.subject LIKE ?{n} ESCAPE '\\' OR p.email LIKE ?{n} ESCAPE '\\'
                   OR p.name LIKE ?{n} ESCAPE '\\' OR a.summary_he LIKE ?{n} ESCAPE '\\')"
        );
    }
    let count_sql = format!(
        "SELECT count(*) FROM mail m JOIN person p ON p.email = m.person_email
         LEFT JOIN analysis a ON a.mail_gmail_id = m.gmail_id
         LEFT JOIN important i ON i.mail_gmail_id = m.gmail_id{where_sql}"
    );
    let total: i64 = conn.query_row(&count_sql, rusqlite::params_from_iter(args.iter()), |r| r.get(0))?;
    let sql = format!(
        "{ROW_SELECT}{where_sql} ORDER BY m.original_sent_at DESC, m.gmail_id DESC LIMIT {PAGE_SIZE} OFFSET {}",
        page * PAGE_SIZE
    );
    let mut st = conn.prepare(&sql)?;
    let rows = st
        .query_map(rusqlite::params_from_iter(args.iter()), map_row)?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(MailPage { items: with_triggers(conn, rows)?, total, page, page_size: PAGE_SIZE })
}

pub fn query_mail(conn: &Connection, id: &str) -> rusqlite::Result<Option<MailDetail>> {
    let row = conn
        .query_row(&format!("{ROW_SELECT} WHERE m.gmail_id = ?1"), [id], map_row)
        .optional()?;
    let Some(mut row) = row else { return Ok(None) };
    row.triggers = triggers_for(conn, id)?;
    let (via_account, attribution_method, date_source, body_text): (Option<String>, String, String, String) =
        conn.query_row(
            "SELECT via_account, attribution_method, date_source, body_text FROM mail WHERE gmail_id = ?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )?;
    let analysis = conn
        .query_row(
            "SELECT summary_he, urgency, urgency_reason_he, threat, threat_reason_he, distress,
                    distress_reason_he, model, analyzed_at FROM analysis WHERE mail_gmail_id = ?1",
            [id],
            |r| {
                Ok(AnalysisOut {
                    summary_he: r.get(0)?,
                    urgency: r.get(1)?,
                    urgency_reason_he: r.get(2)?,
                    threat: r.get(3)?,
                    threat_reason_he: r.get(4)?,
                    distress: r.get(5)?,
                    distress_reason_he: r.get(6)?,
                    model: r.get(7)?,
                    analyzed_at: r.get(8)?,
                })
            },
        )
        .optional()?;
    let keyword_hits = conn
        .prepare("SELECT keyword FROM keyword_hit WHERE mail_gmail_id = ?1 ORDER BY keyword")?
        .query_map([id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    let attachments = conn
        .prepare(
            "SELECT idx, original_name, mime_declared, mime_sniffed, type_group, size, text_status
             FROM attachment WHERE mail_gmail_id = ?1 ORDER BY idx",
        )?
        .query_map([id], |r| {
            Ok(AttachmentMeta {
                idx: r.get(0)?,
                original_name: r.get(1)?,
                mime_declared: r.get(2)?,
                mime_sniffed: r.get(3)?,
                type_group: r.get(4)?,
                size: r.get(5)?,
                text_status: r.get(6)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(Some(MailDetail { row, via_account, attribution_method, date_source, body_text, analysis, keyword_hits, attachments }))
}

pub fn query_important(conn: &Connection) -> rusqlite::Result<Vec<MailRow>> {
    let sql = format!(
        "{ROW_SELECT} WHERE i.mail_gmail_id IS NOT NULL
         ORDER BY (i.handled_at IS NOT NULL), m.original_sent_at DESC, m.gmail_id DESC"
    );
    let rows = conn.prepare(&sql)?.query_map([], map_row)?.collect::<rusqlite::Result<Vec<_>>>()?;
    with_triggers(conn, rows)
}

/// Marks one important mail handled. Returns the number still unhandled.
pub fn handle(conn: &Connection, mail_id: &str) -> rusqlite::Result<i64> {
    conn.execute(
        "UPDATE important SET handled_at = ?2 WHERE mail_gmail_id = ?1 AND handled_at IS NULL",
        params![mail_id, crate::db::now_iso()],
    )?;
    crate::warn::count_unhandled(conn)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_mails(state: State<'_, AppState>, page: i64, filter: Option<MailFilter>) -> Result<MailPage, String> {
    query_mails(&*state.conn()?, page, &filter.unwrap_or_default()).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn get_mail(state: State<'_, AppState>, id: String) -> Result<Option<MailDetail>, String> {
    query_mail(&*state.conn()?, &id).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_important(state: State<'_, AppState>) -> Result<Vec<MailRow>, String> {
    query_important(&*state.conn()?).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn mark_handled(state: State<'_, AppState>, mail_id: String) -> Result<i64, String> {
    let left = handle(&*state.conn()?, &mail_id).map_err(e)?;
    state.warnings.set_unhandled(left);
    Ok(left)
}
