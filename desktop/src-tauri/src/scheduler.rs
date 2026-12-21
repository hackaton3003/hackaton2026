//! Patrol scheduler, app side (SCHED-1..6, PRD §12.6, CONTRACT §3.1).
//!
//! The host (track A) owns the schedule: `run-once.sh` writes `$DATA/state/scheduler.json`. The
//! app only reads it, writes the patrol settings into `settings.json`, and asks for a run by
//! writing `config/run-request.json` (SCHED-6: no root, no systemd rights).

use chrono::{DateTime, FixedOffset};
use serde::Serialize;
use serde_json::{json, Value};
use std::path::Path;
use std::time::{Duration, SystemTime};
use tauri::{AppHandle, Emitter};

use crate::paths;

pub const DEFAULT_INTERVAL_MIN: i64 = 10;
pub const DEFAULT_JITTER_MIN: i64 = 0;

#[derive(Debug, Clone, Serialize, PartialEq, Default)]
pub struct SchedulerStatus {
    pub running: bool,
    pub last_started_at: Option<String>,
    pub next_run_at: Option<String>,
    pub request_pending: bool,
}

/// SCHED-1/2: interval 2..=240, jitter 0..=interval-1.
pub fn valid_patrol(interval: i64, jitter: i64) -> bool {
    (2..=240).contains(&interval) && (0..interval).contains(&jitter)
}

fn read_json(p: &Path) -> Option<Value> {
    let md = std::fs::symlink_metadata(p).ok()?;
    if !md.file_type().is_file() || md.len() > 64 * 1024 {
        return None;
    }
    serde_json::from_slice(&std::fs::read(p).ok()?).ok()
}

fn time(v: &Value, key: &str) -> Option<DateTime<FixedOffset>> {
    DateTime::parse_from_rfc3339(v.get(key)?.as_str()?).ok()
}

fn time_str(v: &Value, key: &str) -> Option<String> {
    time(v, key).map(|t| t.to_rfc3339())
}

/// The patrol values currently in settings.json, or the defaults if missing or invalid (the
/// same fallback the host uses).
pub fn patrol_from_file(dir: &Path) -> (i64, i64) {
    let v = read_json(&dir.join("settings.json")).unwrap_or(Value::Null);
    let i = v.get("patrol_interval_min").and_then(Value::as_i64);
    let j = v.get("patrol_jitter_min").and_then(Value::as_i64);
    match (i, j) {
        (Some(i), Some(j)) if valid_patrol(i, j) => (i, j),
        (Some(i), None) if valid_patrol(i, DEFAULT_JITTER_MIN) => (i, DEFAULT_JITTER_MIN),
        _ => (DEFAULT_INTERVAL_MIN, DEFAULT_JITTER_MIN),
    }
}

/// Reads scheduler.json and run-request.json. A request is pending if `requested_at` is after
/// `last_started_at` (or no run has started yet), exactly as the host decides (§3.1 step 3).
pub fn read_status(data: &Path) -> SchedulerStatus {
    let sched = read_json(&data.join("state/scheduler.json")).unwrap_or(Value::Null);
    let req = read_json(&data.join("config/run-request.json")).unwrap_or(Value::Null);
    let requested = time(&req, "requested_at");
    let started = time(&sched, "last_started_at");
    SchedulerStatus {
        running: sched.get("running").and_then(Value::as_bool).unwrap_or(false),
        last_started_at: time_str(&sched, "last_started_at"),
        next_run_at: time_str(&sched, "next_run_at"),
        request_pending: match (requested, started) {
            (Some(r), Some(s)) => r > s,
            (Some(_), None) => true,
            _ => false,
        },
    }
}

/// SCHED-3/4: writes run-request.json atomically, unless a run is active or a request waits.
pub fn request(data: &Path, now: &str) -> Result<(), String> {
    let st = read_status(data);
    if st.running || st.request_pending {
        return Err("busy".into());
    }
    crate::configfiles::write_json_atomic(&data.join("config/run-request.json"), &json!({ "requested_at": now }))
        .map_err(|e| format!("run-request.json: {e}"))
}

#[tauri::command(rename_all = "snake_case")]
pub async fn request_run() -> Result<(), String> {
    request(&paths::data_dir(), &crate::db::now_iso())
}

fn mtime(p: &Path) -> Option<SystemTime> {
    std::fs::metadata(p).and_then(|m| m.modified()).ok()
}

/// Wakes the UI when scheduler.json or run-request.json changes (by mtime; both are replaced by
/// rename, so polling the path is reliable). Emits `scheduler://changed` with the new status.
pub fn start_watcher(app: AppHandle) {
    std::thread::Builder::new()
        .name("scheduler".into())
        .spawn(move || {
            let data = paths::data_dir();
            let files = [data.join("state/scheduler.json"), data.join("config/run-request.json")];
            let mut last: Vec<Option<SystemTime>> = files.iter().map(|f| mtime(f)).collect();
            loop {
                std::thread::sleep(Duration::from_secs(2));
                let now: Vec<Option<SystemTime>> = files.iter().map(|f| mtime(f)).collect();
                if now != last {
                    last = now;
                    let _ = app.emit("scheduler://changed", read_status(&data));
                }
            }
        })
        .expect("spawn scheduler thread");
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(p: &Path, v: Value) {
        crate::configfiles::write_json_atomic(p, &v).unwrap();
    }

    #[test]
    fn patrol_rules() {
        assert!(valid_patrol(10, 0) && valid_patrol(10, 9) && valid_patrol(2, 1) && valid_patrol(240, 239));
        assert!(!valid_patrol(1, 0) && !valid_patrol(241, 0) && !valid_patrol(10, 10) && !valid_patrol(10, -1));
        let d = tempfile::tempdir().unwrap();
        assert_eq!(patrol_from_file(d.path()), (10, 0));
        write(&d.path().join("settings.json"), json!({"patrol_interval_min": 30, "patrol_jitter_min": 30}));
        assert_eq!(patrol_from_file(d.path()), (10, 0), "invalid pair: host defaults");
        write(&d.path().join("settings.json"), json!({"patrol_interval_min": 30, "patrol_jitter_min": 5}));
        assert_eq!(patrol_from_file(d.path()), (30, 5));
    }

    #[test]
    fn request_is_flood_safe() {
        let d = tempfile::tempdir().unwrap();
        let data = d.path();
        // No scheduler.json yet: idle, nothing pending; a request is accepted once.
        assert_eq!(read_status(data), SchedulerStatus::default());
        request(data, "2026-12-21T17:05:00+02:00").unwrap();
        assert!(read_status(data).request_pending);
        assert_eq!(request(data, "2026-12-21T17:05:01+02:00").unwrap_err(), "busy", "at most one request waits");

        // The host starts the run: running, and the request is no longer pending.
        write(
            &data.join("state/scheduler.json"),
            json!({"running": true, "last_started_at": "2026-12-21T17:05:03+02:00", "next_run_at": "2026-12-21T17:15:03+02:00"}),
        );
        let st = read_status(data);
        assert!(st.running && !st.request_pending);
        assert_eq!(st.next_run_at.as_deref(), Some("2026-12-21T17:15:03+02:00"));
        assert_eq!(request(data, "2026-12-21T17:06:00+02:00").unwrap_err(), "busy", "no request while a run is active");

        // Idle again: a new request is accepted. Offsets are compared as instants.
        write(&data.join("state/scheduler.json"), json!({"running": false, "last_started_at": "2026-12-21T17:05:03+02:00"}));
        request(data, "2026-12-21T15:06:00Z").unwrap();
        assert!(read_status(data).request_pending);
        assert_eq!(std::fs::read_dir(data.join("config")).unwrap().count(), 1, "no temp file left");
    }
}
