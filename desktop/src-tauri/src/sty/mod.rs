//! STY-3/4 + IMP-1b: per-person writing baselines and flags (CONTRACT §6).
//!
//! `on_ingested` runs inside B's ingest transaction. It only reads the `style_features`
//! JSON that the VM computed (numbers), never mail text.

pub mod stats;
#[cfg(test)]
pub(crate) mod testutil;

use std::collections::BTreeSet;

use chrono::{DateTime, FixedOffset};
use rusqlite::{params, Connection, OptionalExtension};
use serde::{Deserialize, Serialize};
use tauri::State;

use crate::state::{e, AppState};

use stats::{baseline, evaluate, Features, Signal, Thresholds};

pub const STYLE_REASON_HE: &str = "שינוי בדפוס כתיבה";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SignalJson {
    pub feature: String,
    pub value: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mean: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub std: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub z: Option<f64>,
}

fn r3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

impl From<&Signal> for SignalJson {
    fn from(s: &Signal) -> Self {
        Self { feature: s.feature.to_string(), value: r3(s.value), mean: Some(r3(s.mean)), std: Some(r3(s.std)), z: Some((s.z * 10.0).round() / 10.0) }
    }
}

/// Numeric setting from `settings`, falling back to the CONTRACT §6 default.
pub fn setting<T: std::str::FromStr>(c: &Connection, key: &str, default: T) -> T {
    c.query_row("SELECT value FROM settings WHERE key = ?1", [key], |r| r.get::<_, String>(0))
        .optional()
        .ok()
        .flatten()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(default)
}

pub fn thresholds(c: &Connection) -> Thresholds {
    let d = Thresholds::default();
    let sigma: f64 = setting(c, "sty_sigma", d.sigma);
    Thresholds {
        min_baseline: setting(c, "sty_min_baseline", d.min_baseline).max(1),
        window: setting(c, "sty_window", d.window).max(1),
        sigma: if sigma.is_finite() && sigma > 0.0 { sigma } else { d.sigma },
        min_features: setting(c, "sty_min_features", d.min_features).max(1),
    }
}

fn now() -> String {
    chrono::Local::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, false)
}

struct Row {
    id: String,
    at: Option<DateTime<FixedOffset>>,
    at_raw: String,
    features: Option<Features>,
    flagged: bool,
}

fn parse_features(json: &str) -> Option<Features> {
    let v: Features = serde_json::from_str(json).ok()?;
    Some(v.into_iter().filter(|(_, x)| x.is_finite()).collect())
}

/// The person's analyzed mails with features, oldest first (by real instant, then id).
fn person_rows(c: &Connection, email: &str) -> rusqlite::Result<Vec<Row>> {
    let mut st = c.prepare(
        "SELECT m.gmail_id, m.original_sent_at, m.style_features,
                EXISTS(SELECT 1 FROM style_flag f WHERE f.mail_gmail_id = m.gmail_id)
         FROM mail m WHERE m.person_email = ?1 AND m.analysis_state = 'analyzed' AND m.style_features IS NOT NULL",
    )?;
    let mut rows: Vec<Row> = st
        .query_map([email], |r| {
            let at_raw: String = r.get(1)?;
            let json: String = r.get(2)?;
            Ok(Row { id: r.get(0)?, at: DateTime::parse_from_rfc3339(&at_raw).ok(), at_raw, features: parse_features(&json), flagged: r.get(3)? })
        })?
        .collect::<Result<_, _>>()?;
    rows.retain(|r| r.features.is_some());
    // One total order: real instant (unparseable dates first), then raw text, then id.
    rows.sort_by_cached_key(|r| (r.at.map(|d| d.timestamp_micros()), r.at_raw.clone(), r.id.clone()));
    Ok(rows)
}

/// Ingest hook, step 2 of CONTRACT §6 "Ingest order". `conn` is B's ingest transaction under
/// a savepoint: an `Err` rolls back only this hook's changes. A `style` trigger always comes
/// with an `important` row (INSERT OR IGNORE, `first_triggered_at` = now).
pub fn on_ingested(conn: &Connection, new_analyzed_ids: &[String]) -> Result<(), String> {
    flag_new(conn, new_analyzed_ids).map_err(e)
}

/// STY-3 for the given mails: z-scores against the person's earlier unflagged mails, flag
/// rows, then the refreshed baseline.
pub fn flag_new(tx: &Connection, new_analyzed_ids: &[String]) -> rusqlite::Result<()> {
    let t = thresholds(tx);
    let wanted: BTreeSet<&str> = new_analyzed_ids.iter().map(String::as_str).collect();
    let mut people: Vec<String> = Vec::new();
    for id in &wanted {
        if let Some(p) = tx.query_row("SELECT person_email FROM mail WHERE gmail_id = ?1", [id], |r| r.get::<_, String>(0)).optional()? {
            if !people.contains(&p) {
                people.push(p);
            }
        }
    }
    for email in &people {
        let mut rows = person_rows(tx, email)?;
        for i in 0..rows.len() {
            if !wanted.contains(rows[i].id.as_str()) || rows[i].flagged {
                continue;
            }
            let earlier = &rows[..i];
            let history: Vec<Features> = earlier.iter().rev().filter(|r| !r.flagged).filter_map(|r| r.features.clone()).collect();
            let f = rows[i].features.clone().unwrap_or_default();
            if let Some(signals) = evaluate(&history, earlier.len(), &f, &t) {
                write_flag(tx, &rows[i].id, email, &signals)?;
                rows[i].flagged = true;
            }
        }
        update_baseline(tx, email, &rows, &t)?;
    }
    Ok(())
}

fn write_flag(tx: &Connection, mail_id: &str, email: &str, signals: &[Signal]) -> rusqlite::Result<()> {
    let mut list: Vec<SignalJson> = signals.iter().map(SignalJson::from).collect();
    let distress: Option<i64> = tx.query_row("SELECT distress FROM analysis WHERE mail_gmail_id = ?1", [mail_id], |r| r.get(0)).optional()?;
    if let Some(d) = distress {
        list.push(SignalJson { feature: "distress".into(), value: d as f64, mean: None, std: None, z: None });
    }
    let json = serde_json::to_string(&list).unwrap_or_else(|_| "[]".into());
    let ts = now();
    tx.execute(
        "INSERT OR REPLACE INTO style_flag(mail_gmail_id, person_email, signals_json, created_at) VALUES (?1, ?2, ?3, ?4)",
        params![mail_id, email, json, ts],
    )?;
    tx.execute("DELETE FROM important_trigger WHERE mail_gmail_id = ?1 AND type = 'style'", [mail_id])?;
    tx.execute(
        "INSERT INTO important_trigger(mail_gmail_id, type, score, keyword, reason_he, signals_json) VALUES (?1, 'style', NULL, NULL, ?2, ?3)",
        params![mail_id, STYLE_REASON_HE, json],
    )?;
    tx.execute("INSERT OR IGNORE INTO important(mail_gmail_id, first_triggered_at) VALUES (?1, ?2)", params![mail_id, ts])?;
    Ok(())
}

fn update_baseline(tx: &Connection, email: &str, rows: &[Row], t: &Thresholds) -> rusqlite::Result<()> {
    let window: Vec<Features> = rows.iter().rev().filter(|r| !r.flagged).take(t.window).filter_map(|r| r.features.clone()).collect();
    tx.execute("DELETE FROM style_baseline WHERE person_email = ?1", [email])?;
    let ts = now();
    for s in baseline(&window) {
        tx.execute(
            "INSERT INTO style_baseline(person_email, feature, mean, std, n, updated_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            params![email, s.feature, s.mean, s.std, s.n as i64, ts],
        )?;
    }
    Ok(())
}

// ---------- read side (commands get_style / get_person_style) ----------

#[tauri::command(rename_all = "snake_case")]
pub async fn get_style(state: State<'_, AppState>, mail_id: String) -> Result<serde_json::Value, String> {
    let c = state.conn()?;
    serde_json::to_value(mail_style(&c, &mail_id).map_err(e)?).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn get_person_style(state: State<'_, AppState>, email: String) -> Result<serde_json::Value, String> {
    let c = state.conn()?;
    serde_json::to_value(person_style(&c, &email).map_err(e)?).map_err(e)
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct MailStyle {
    pub mail_id: String,
    pub flagged: bool,
    pub signals: Vec<SignalJson>,
    pub distress: Option<i64>,
    pub distress_reason_he: Option<String>,
    /// true when the VM raised a `distress` trigger (distress >= threshold).
    pub distress_triggered: bool,
}

pub fn mail_style(c: &Connection, mail_id: &str) -> rusqlite::Result<MailStyle> {
    let signals: Option<String> = c.query_row("SELECT signals_json FROM style_flag WHERE mail_gmail_id = ?1", [mail_id], |r| r.get(0)).optional()?;
    let (distress, reason) = c
        .query_row("SELECT distress, distress_reason_he FROM analysis WHERE mail_gmail_id = ?1", [mail_id], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)))
        .optional()?
        .map_or((None, None), |(d, r)| (Some(d), Some(r)));
    let distress_triggered: bool =
        c.query_row("SELECT EXISTS(SELECT 1 FROM important_trigger WHERE mail_gmail_id = ?1 AND type = 'distress')", [mail_id], |r| r.get(0))?;
    Ok(MailStyle {
        mail_id: mail_id.to_string(),
        flagged: signals.is_some(),
        signals: signals.and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default(),
        distress,
        distress_reason_he: reason,
        distress_triggered,
    })
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct FeatureStat {
    pub feature: String,
    pub mean: f64,
    pub std: f64,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct FlagSummary {
    pub mail_id: String,
    pub sent_at: String,
    pub signals: Vec<SignalJson>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct PersonStyle {
    pub email: String,
    /// Mails in the current baseline (last `sty_window` unflagged analyzed mails).
    pub baseline_n: i64,
    /// Analyzed mails with style features (flagged included).
    pub analyzed_n: i64,
    pub min_baseline: i64,
    /// STY-3: false until the person has at least `sty_min_baseline` analyzed mails.
    pub has_baseline: bool,
    pub features: Vec<FeatureStat>,
    pub recent_flags: Vec<FlagSummary>,
}

pub fn person_style(c: &Connection, email: &str) -> rusqlite::Result<PersonStyle> {
    let t = thresholds(c);
    let analyzed: i64 = c.query_row(
        "SELECT COUNT(*) FROM mail WHERE person_email = ?1 AND analysis_state = 'analyzed' AND style_features IS NOT NULL",
        [email],
        |r| r.get(0),
    )?;
    let mut st = c.prepare("SELECT feature, mean, std, n FROM style_baseline WHERE person_email = ?1")?;
    let mut n = 0i64;
    let mut stats: Vec<(usize, FeatureStat)> = st
        .query_map([email], |r| Ok((r.get::<_, String>(0)?, r.get::<_, f64>(1)?, r.get::<_, f64>(2)?, r.get::<_, i64>(3)?)))?
        .filter_map(Result::ok)
        .map(|(feature, mean, std, k)| {
            n = n.max(k);
            let pos = stats::FEATURE_KEYS.iter().position(|x| *x == feature).unwrap_or(usize::MAX);
            (pos, FeatureStat { feature, mean: r3(mean), std: r3(std) })
        })
        .collect();
    stats.sort_by_key(|(p, _)| *p);
    let mut st = c.prepare(
        "SELECT f.mail_gmail_id, m.original_sent_at, f.signals_json FROM style_flag f JOIN mail m ON m.gmail_id = f.mail_gmail_id
         WHERE f.person_email = ?1 ORDER BY m.original_sent_at DESC LIMIT 10",
    )?;
    let recent_flags = st
        .query_map([email], |r| {
            let json: String = r.get(2)?;
            Ok(FlagSummary { mail_id: r.get(0)?, sent_at: r.get(1)?, signals: serde_json::from_str(&json).unwrap_or_default() })
        })?
        .collect::<Result<_, _>>()?;
    Ok(PersonStyle {
        email: email.to_string(),
        baseline_n: n,
        analyzed_n: analyzed,
        min_baseline: t.min_baseline as i64,
        has_baseline: analyzed >= t.min_baseline as i64,
        features: stats.into_iter().map(|(_, s)| s).collect(),
        recent_flags,
    })
}

#[cfg(test)]
mod tests;
