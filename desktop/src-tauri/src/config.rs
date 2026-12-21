//! Rules + Settings (APP-4): keywords, settings and run status.

use regex::Regex;
use rusqlite::{params, Connection, OptionalExtension};
use serde::Serialize;
use std::collections::{BTreeMap, HashMap};
use std::sync::LazyLock;
use tauri::State;

use crate::configfiles;
use crate::state::{e, AppState};

pub const KEYWORD_MAX_LEN: usize = 100;
pub const KEYWORDS_MAX: usize = 500;

static TOPIC: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[a-z0-9_-]{16,64}$").unwrap());
static MODEL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[A-Za-z0-9._:/-]{1,100}$").unwrap());

/// Cleans the keyword list: trims, drops empties and control characters, de-duplicates.
pub fn clean_keywords(list: &[String]) -> Result<Vec<String>, String> {
    let mut out: Vec<String> = vec![];
    for k in list {
        let k = k.trim();
        if k.is_empty() {
            continue;
        }
        if k.chars().count() > KEYWORD_MAX_LEN {
            return Err(format!("keyword longer than {KEYWORD_MAX_LEN} characters"));
        }
        if k.chars().any(char::is_control) {
            return Err("keyword contains a control character".into());
        }
        if !out.iter().any(|o| o == k) {
            out.push(k.to_string());
        }
    }
    if out.len() > KEYWORDS_MAX {
        return Err(format!("more than {KEYWORDS_MAX} keywords"));
    }
    Ok(out)
}

pub fn save_keywords(conn: &Connection, list: &[String]) -> Result<Vec<String>, String> {
    let list = clean_keywords(list)?;
    let tx = conn.unchecked_transaction().map_err(e)?;
    tx.execute("DELETE FROM keyword", []).map_err(e)?;
    for k in &list {
        tx.execute("INSERT OR IGNORE INTO keyword(keyword) VALUES (?1)", [k]).map_err(e)?;
    }
    tx.commit().map_err(e)?;
    configfiles::write_keywords(conn)?;
    Ok(list)
}

fn int_in(v: &str, lo: i64, hi: i64) -> bool {
    v.trim().parse::<i64>().map(|n| (lo..=hi).contains(&n)).unwrap_or(false)
}

/// Returns the normalised value, or an error naming the key.
pub fn validate_setting(key: &str, value: &str) -> Result<String, String> {
    // PUSH-3 (one fixed topic): the topic is checked and stored exactly as entered, never
    // trimmed or rewritten; anything else is trimmed.
    let v = if key == "ntfy_topic" { value } else { value.trim() };
    let ok = match key {
        "sound_interval_min" => int_in(v, 1, 120),
        "ntfy_topic" => TOPIC.is_match(v),
        "sty_min_baseline" => int_in(v, 1, 1000),
        "sty_window" => int_in(v, 2, 1000),
        "sty_sigma" => v.parse::<f64>().map(|f| (0.5..=10.0).contains(&f)).unwrap_or(false),
        "sty_min_features" => int_in(v, 1, 15),
        "area_window_h" | "inc_window_h" => int_in(v, 1, 720),
        "inc_min_people" => int_in(v, 2, 100),
        "inc_threat_min" | "distress_threshold" => int_in(v, 0, 10),
        "model" => MODEL.is_match(v),
        // SCHED-1/2; the pair (jitter < interval) is checked in save_settings.
        "patrol_interval_min" => int_in(v, 2, 240),
        "patrol_jitter_min" => int_in(v, 0, 239),
        _ => return Err(format!("unknown setting: {key}")),
    };
    if ok {
        Ok(v.to_string())
    } else {
        Err(format!("invalid value for {key}"))
    }
}

const PATROL_KEYS: [&str; 2] = ["patrol_interval_min", "patrol_jitter_min"];

/// app.sqlite settings plus the patrol pair from settings.json (where it lives, CONTRACT §3).
pub fn read_settings(conn: &Connection) -> rusqlite::Result<BTreeMap<String, String>> {
    let mut m: BTreeMap<String, String> = conn
        .prepare("SELECT key, value FROM settings")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?;
    let (i, j) = crate::scheduler::patrol_from_file(&crate::paths::config_dir());
    m.insert(PATROL_KEYS[0].into(), i.to_string());
    m.insert(PATROL_KEYS[1].into(), j.to_string());
    Ok(m)
}

/// The patrol pair after applying `map` over `current`, checked as a pair (SCHED-2).
fn patrol_after(map: &HashMap<String, String>, current: (i64, i64)) -> Result<(i64, i64), String> {
    let get = |k: &str, d: i64| map.get(k).map(|v| v.trim().parse::<i64>().unwrap_or(-1)).unwrap_or(d);
    let pair = (get(PATROL_KEYS[0], current.0), get(PATROL_KEYS[1], current.1));
    if crate::scheduler::valid_patrol(pair.0, pair.1) {
        Ok(pair)
    } else {
        Err("invalid value for patrol_jitter_min".into())
    }
}

/// Validates every entry first, then saves all of them. Returns the keys that changed.
pub fn save_settings(conn: &Connection, map: &HashMap<String, String>) -> Result<Vec<String>, String> {
    let mut clean = vec![];
    for (k, v) in map {
        clean.push((k.clone(), validate_setting(k, v)?));
    }
    let current = read_settings(conn).map_err(e)?;
    let cur_patrol = crate::scheduler::patrol_from_file(&crate::paths::config_dir());
    let patrol = patrol_after(map, cur_patrol)?;
    let tx = conn.unchecked_transaction().map_err(e)?;
    let mut changed = vec![];
    for (k, v) in &clean {
        if PATROL_KEYS.contains(&k.as_str()) {
            if current.get(k) != Some(v) {
                changed.push(k.clone());
            }
            continue; // lives in settings.json only
        }
        if current.get(k) != Some(v) {
            tx.execute(
                "INSERT INTO settings(key, value) VALUES (?1, ?2)
                 ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                params![k, v],
            )
            .map_err(e)?;
            changed.push(k.clone());
        }
    }
    tx.commit().map_err(e)?;
    if changed.iter().any(|k| matches!(k.as_str(), "model" | "distress_threshold" | "patrol_interval_min" | "patrol_jitter_min")) {
        configfiles::write_settings_with(conn, patrol)?;
    }
    Ok(changed)
}

#[derive(Debug, Clone, Serialize)]
pub struct RunRow {
    pub run_id: String,
    pub ingested_at: String,
    pub source: String,
    pub result: String,
    pub error_code: Option<String>,
    pub error_message: Option<String>,
    pub pending_count: i64,
    pub first_run: bool,
}

#[derive(Debug, Serialize)]
pub struct RunStatus {
    pub last_run: Option<RunRow>,
    /// The latest error run, if it is newer than the latest good run.
    pub last_error: Option<RunRow>,
    pub last_ok_at: Option<String>,
    /// Mails still waiting for analysis (IN-7).
    pub pending_count: i64,
    pub unhandled_important: i64,
    pub runs_total: i64,
    pub last_push: Option<crate::push::PushResult>,
    pub data_dir: String,
    /// SCHED-5, read from `$DATA/state/scheduler.json` and `config/run-request.json`.
    pub scheduler: crate::scheduler::SchedulerStatus,
}

fn run_row(conn: &Connection, where_sql: &str) -> rusqlite::Result<Option<RunRow>> {
    conn.query_row(
        &format!(
            "SELECT run_id, ingested_at, source, result, error_code, error_message, pending_count, first_run
             FROM run {where_sql} ORDER BY run_id DESC LIMIT 1"
        ),
        [],
        |r| {
            Ok(RunRow {
                run_id: r.get(0)?,
                ingested_at: r.get(1)?,
                source: r.get(2)?,
                result: r.get(3)?,
                error_code: r.get(4)?,
                error_message: r.get(5)?,
                pending_count: r.get(6)?,
                first_run: r.get(7)?,
            })
        },
    )
    .optional()
}

pub fn query_run_status(conn: &Connection) -> rusqlite::Result<RunStatus> {
    let last_run = run_row(conn, "")?;
    let last_ok = run_row(conn, "WHERE result = 'ok'")?;
    let last_err = run_row(conn, "WHERE result = 'error'")?;
    let last_error = match (&last_err, &last_ok) {
        (Some(er), Some(ok)) if er.run_id < ok.run_id => None,
        _ => last_err,
    };
    Ok(RunStatus {
        last_ok_at: last_ok.map(|r| r.ingested_at),
        last_run,
        last_error,
        pending_count: conn.query_row(
            "SELECT count(*) FROM mail WHERE analysis_state = 'pending_analysis'",
            [],
            |r| r.get(0),
        )?,
        unhandled_important: crate::warn::count_unhandled(conn)?,
        runs_total: conn.query_row("SELECT count(*) FROM run", [], |r| r.get(0))?,
        last_push: None,
        data_dir: crate::paths::data_dir().display().to_string(),
        scheduler: crate::scheduler::read_status(&crate::paths::data_dir(), crate::scheduler::now()),
    })
}

#[tauri::command(rename_all = "snake_case")]
pub async fn get_keywords(state: State<'_, AppState>) -> Result<Vec<String>, String> {
    let conn = state.conn()?;
    let list = conn
        .prepare("SELECT keyword FROM keyword ORDER BY keyword")
        .and_then(|mut st| st.query_map([], |r| r.get(0))?.collect())
        .map_err(e)?;
    Ok(list)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_keywords(state: State<'_, AppState>, list: Vec<String>) -> Result<Vec<String>, String> {
    save_keywords(&*state.conn()?, &list)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn get_settings(state: State<'_, AppState>) -> Result<BTreeMap<String, String>, String> {
    read_settings(&*state.conn()?).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_settings(state: State<'_, AppState>, map: HashMap<String, String>) -> Result<Vec<String>, String> {
    let conn = state.conn()?;
    let changed = save_settings(&conn, &map)?;
    if changed.iter().any(|k| k.starts_with("inc_")) {
        crate::incident::recompute_all(&conn); // INC-1: the thresholds are settings
    }
    if changed.iter().any(|k| k == "sound_interval_min") {
        if let Some(m) = crate::db::setting_i64(&conn, "sound_interval_min") {
            state.warnings.set_interval_min(m);
        }
    }
    Ok(changed)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn run_status(state: State<'_, AppState>) -> Result<RunStatus, String> {
    let mut s = query_run_status(&*state.conn()?).map_err(e)?;
    s.last_push = state.last_push.lock().map_err(e)?.clone();
    Ok(s)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_validation() {
        assert!(validate_setting("ntfy_topic", "abcdefghijklmnop").is_ok());
        assert!(validate_setting("ntfy_topic", "short").is_err());
        assert!(validate_setting("ntfy_topic", "UPPERCASEUPPERCASE").is_err());
        assert!(validate_setting("ntfy_topic", " abcdefghijklmnop").is_err(), "never trimmed (PUSH-3)");
        assert!(validate_setting("ntfy_topic", "Abcdefghijklmnop").is_err(), "never lower-cased (PUSH-3)");
        assert!(validate_setting("sound_interval_min", "0").is_err());
        assert!(validate_setting("sty_sigma", "2.5").is_ok());
        assert!(validate_setting("nope", "1").is_err());
        assert!(validate_setting("model", "qwen2.5:7b-instruct-q4_K_M").is_ok());
        assert!(validate_setting("model", "x; rm -rf /").is_err());
        assert!(validate_setting("patrol_interval_min", "1").is_err());
        assert!(validate_setting("patrol_interval_min", "240").is_ok());
        let m = |i: &str, j: &str| HashMap::from([(PATROL_KEYS[0].to_string(), i.to_string()), (PATROL_KEYS[1].to_string(), j.to_string())]);
        assert_eq!(patrol_after(&m("10", "5"), (10, 0)), Ok((10, 5)));
        assert!(patrol_after(&m("10", "10"), (10, 0)).is_err());
        // Lowering the interval alone below the current jitter is refused too.
        let only_i = HashMap::from([(PATROL_KEYS[0].to_string(), "4".to_string())]);
        assert!(patrol_after(&only_i, (10, 5)).is_err());
    }

    #[test]
    fn keyword_cleaning() {
        let v = clean_keywords(&[" דחוף ".into(), "".into(), "דחוף".into(), "عاجل".into()]).unwrap();
        assert_eq!(v, vec!["דחוף", "عاجل"]);
        assert!(clean_keywords(&["a\u{0}b".into()]).is_err());
    }
}
