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

/// The VM's hard limit (`timeout 540`) plus a margin: a `running: true` older than this is
/// stale (the host crashed mid-run), and "run now" is allowed again.
pub const STALE_RUNNING_SECS: i64 = 540 + 60;
/// A `requested_at` this far in the future is ignored (a bad clock must not block requests).
pub const MAX_FUTURE_REQUEST_SECS: i64 = 5 * 60;
/// A waiting request the host has not acted on within this time (minutely tick + 60 s cooldown
/// + 10 s check, with margin) is stale: the host service is probably stopped. It no longer
/// blocks "run now", and the UI says so. Counted from the request, or from the end of the last
/// run if that is later (a request made during a run waits for it), never while a run is active.
pub const REQUEST_TTL_SECS: i64 = 3 * 60;

/// SCHED-7: the host's reachability check before a run. `code` is NET_DNS, GMAIL_UNREACHABLE,
/// OLLAMA_DOWN or MODEL_MISSING when `ok` is false.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct LastCheck {
    pub ok: bool,
    pub code: Option<String>,
    pub at: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq, Default)]
pub struct SchedulerStatus {
    pub running: bool,
    pub last_started_at: Option<String>,
    pub next_run_at: Option<String>,
    pub request_pending: bool,
    pub last_check: Option<LastCheck>,
    /// When the host last decided to run but its check failed (no VM started).
    pub last_attempt_at: Option<String>,
    /// scheduler.json says running, but the start is older than STALE_RUNNING_SECS.
    pub stale_running: bool,
    /// A request waited longer than REQUEST_TTL_SECS without the host acting on it.
    pub request_stale: bool,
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

fn code_ok(c: &str) -> bool {
    !c.is_empty() && c.len() <= 40 && c.bytes().all(|b| b.is_ascii_uppercase() || b == b'_')
}

/// Reads scheduler.json and run-request.json (CONTRACT §3.1). A request is pending if
/// `requested_at` is after both `last_started_at` and `last_attempt_at` (a failed check uses
/// the request up, SCHED-7), and not more than 5 minutes in the future.
pub fn read_status(data: &Path, now: DateTime<FixedOffset>) -> SchedulerStatus {
    let sched = read_json(&data.join("state/scheduler.json")).unwrap_or(Value::Null);
    let req = read_json(&data.join("config/run-request.json")).unwrap_or(Value::Null);
    let requested = time(&req, "requested_at").filter(|r| (*r - now).num_seconds() <= MAX_FUTURE_REQUEST_SECS);
    let started = time(&sched, "last_started_at");
    let attempted = time(&sched, "last_attempt_at");
    let says_running = sched.get("running").and_then(Value::as_bool).unwrap_or(false);
    let stale = says_running && started.is_none_or(|s| (now - s).num_seconds() > STALE_RUNNING_SECS);
    let last_check = sched.get("last_check").filter(|v| v.is_object()).map(|v| LastCheck {
        ok: v.get("ok").and_then(Value::as_bool).unwrap_or(true),
        code: v.get("code").and_then(Value::as_str).filter(|c| code_ok(c)).map(str::to_string),
        at: time_str(v, "at"),
    });
    let running = says_running && !stale;
    let waiting = match requested {
        Some(r) => started.is_none_or(|s| r > s) && attempted.is_none_or(|a| r > a),
        None => false,
    };
    let finished = time(&sched, "last_finished_at");
    let request_stale = waiting
        && !running
        && requested.is_some_and(|r| {
            let since = finished.filter(|f| *f > r).unwrap_or(r);
            (now - since).num_seconds() > REQUEST_TTL_SECS
        });
    SchedulerStatus {
        running,
        last_started_at: time_str(&sched, "last_started_at"),
        next_run_at: time_str(&sched, "next_run_at"),
        request_pending: waiting && !request_stale,
        request_stale,
        last_check,
        last_attempt_at: time_str(&sched, "last_attempt_at"),
        stale_running: stale,
    }
}

pub fn now() -> DateTime<FixedOffset> {
    chrono::Local::now().fixed_offset()
}

/// SCHED-3/4: writes run-request.json atomically, unless a run is active or a request waits.
pub fn request(data: &Path, now: DateTime<FixedOffset>) -> Result<(), String> {
    let st = read_status(data, now);
    if st.running || st.request_pending {
        return Err("busy".into());
    }
    // Milliseconds, so a click in the same second as the host's last_attempt_at still counts.
    let at = now.to_rfc3339_opts(chrono::SecondsFormat::Millis, false);
    crate::configfiles::write_json_atomic(&data.join("config/run-request.json"), &json!({ "requested_at": at }))
        .map_err(|e| format!("run-request.json: {e}"))
}

#[tauri::command(rename_all = "snake_case")]
pub async fn request_run() -> Result<(), String> {
    request(&paths::data_dir(), now())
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
                let cur: Vec<Option<SystemTime>> = files.iter().map(|f| mtime(f)).collect();
                if cur != last {
                    last = cur;
                    let _ = app.emit("scheduler://changed", read_status(&data, now()));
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

    fn t(s: &str) -> DateTime<FixedOffset> {
        DateTime::parse_from_rfc3339(s).unwrap()
    }

    #[test]
    fn request_is_flood_safe() {
        let d = tempfile::tempdir().unwrap();
        let data = d.path();
        let now = t("2026-12-21T17:05:00+02:00");
        // No scheduler.json yet: idle, nothing pending; a request is accepted once.
        assert_eq!(read_status(data, now), SchedulerStatus::default());
        request(data, now).unwrap();
        assert!(read_status(data, now).request_pending);
        assert_eq!(request(data, t("2026-12-21T17:05:01+02:00")).unwrap_err(), "busy", "at most one request waits");

        // The host starts the run: running, and the request is no longer pending.
        write(
            &data.join("state/scheduler.json"),
            json!({"running": true, "last_started_at": "2026-12-21T17:05:03+02:00", "next_run_at": "2026-12-21T17:15:03+02:00"}),
        );
        let st = read_status(data, t("2026-12-21T17:06:00+02:00"));
        assert!(st.running && !st.request_pending && !st.stale_running);
        assert_eq!(st.next_run_at.as_deref(), Some("2026-12-21T17:15:03+02:00"));
        assert_eq!(request(data, t("2026-12-21T17:06:00+02:00")).unwrap_err(), "busy", "no request while a run is active");

        // Idle again: a new request is accepted. Offsets are compared as instants.
        write(&data.join("state/scheduler.json"), json!({"running": false, "last_started_at": "2026-12-21T17:05:03+02:00"}));
        request(data, t("2026-12-21T15:06:00Z")).unwrap();
        assert!(read_status(data, t("2026-12-21T15:06:01Z")).request_pending);
        assert_eq!(std::fs::read_dir(data.join("config")).unwrap().count(), 1, "no temp file left");
    }

    #[test]
    fn failed_check_uses_the_request_up() {
        let d = tempfile::tempdir().unwrap();
        let data = d.path();
        request(data, t("2026-12-21T17:05:00+02:00")).unwrap();
        // SCHED-7: the host's check failed, no VM started; it wrote last_attempt_at and last_check.
        write(
            &data.join("state/scheduler.json"),
            json!({"running": false, "last_started_at": "2026-12-21T16:50:00+02:00",
                   "last_attempt_at": "2026-12-21T17:05:04+02:00", "next_run_at": "2026-12-21T17:15:04+02:00",
                   "last_check": {"ok": false, "code": "GMAIL_UNREACHABLE", "at": "2026-12-21T17:05:04+02:00"}}),
        );
        let now = t("2026-12-21T17:05:10+02:00");
        let st = read_status(data, now);
        assert!(!st.request_pending, "the request is used up");
        assert!(!st.running);
        let lc = st.last_check.unwrap();
        assert_eq!((lc.ok, lc.code.as_deref()), (false, Some("GMAIL_UNREACHABLE")));
        assert_eq!(st.last_attempt_at.as_deref(), Some("2026-12-21T17:05:04+02:00"));
        // "Run now" works again at once.
        request(data, now).unwrap();
        assert!(read_status(data, now).request_pending);
    }

    #[test]
    fn unanswered_request_expires() {
        let d = tempfile::tempdir().unwrap();
        let data = d.path();
        request(data, t("2026-12-21T17:00:00.250+02:00")).unwrap();
        let raw = std::fs::read_to_string(data.join("config/run-request.json")).unwrap();
        assert!(raw.contains("17:00:00.250+02:00"), "requested_at has milliseconds: {raw}");
        let st = read_status(data, t("2026-12-21T17:02:59+02:00"));
        assert!(st.request_pending && !st.request_stale);
        // The host never acted (service stopped): after ~3 minutes it no longer blocks.
        let late = t("2026-12-21T17:03:02+02:00");
        let st = read_status(data, late);
        assert!(!st.request_pending && st.request_stale);
        request(data, late).unwrap();

        // A request made during a run waits for the run, and its 3 minutes start at the run's end.
        write(&data.join("state/scheduler.json"), json!({"running": true, "last_started_at": "2026-12-21T17:02:00+02:00"}));
        request(data, t("2026-12-21T17:03:30+02:00")).unwrap_err();
        let st = read_status(data, t("2026-12-21T17:09:00+02:00"));
        assert!(st.running && !st.request_stale);
        write(
            &data.join("state/scheduler.json"),
            json!({"running": false, "last_started_at": "2026-12-21T17:02:00+02:00", "last_finished_at": "2026-12-21T17:09:30+02:00"}),
        );
        let st = read_status(data, t("2026-12-21T17:11:00+02:00"));
        assert!(st.request_pending && !st.request_stale, "1.5 min after the run ended");
        assert!(read_status(data, t("2026-12-21T17:12:31+02:00")).request_stale);
    }

    #[test]
    fn same_second_click_counts() {
        let d = tempfile::tempdir().unwrap();
        let data = d.path();
        write(
            &data.join("state/scheduler.json"),
            json!({"running": false, "last_attempt_at": "2026-12-21T17:05:04+02:00",
                   "last_check": {"ok": false, "code": "NET_DNS", "at": "2026-12-21T17:05:04+02:00"}}),
        );
        let now = t("2026-12-21T17:05:04.600+02:00");
        request(data, now).unwrap();
        assert!(read_status(data, now).request_pending, "a click later in the same second is not lost");
    }

    #[test]
    fn stale_running_and_future_requests() {
        let d = tempfile::tempdir().unwrap();
        let data = d.path();
        write(&data.join("state/scheduler.json"), json!({"running": true, "last_started_at": "2026-12-21T17:00:00+02:00"}));
        let st = read_status(data, t("2026-12-21T17:09:59+02:00"));
        assert!(st.running && !st.stale_running, "599 s: still running");
        let late = t("2026-12-21T17:10:01+02:00");
        let st = read_status(data, late);
        assert!(!st.running && st.stale_running, "over 540 s + margin: stale");
        request(data, late).unwrap();

        // A requested_at more than 5 minutes ahead is ignored, so it can't block "run now".
        write(&data.join("config/run-request.json"), json!({"requested_at": "2026-12-21T18:00:00+02:00"}));
        assert!(!read_status(data, late).request_pending);
        request(data, late).unwrap();
        // A bad code is not passed on.
        write(&data.join("state/scheduler.json"), json!({"running": false, "last_check": {"ok": false, "code": "<b>x", "at": "x"}}));
        let lc = read_status(data, late).last_check.unwrap();
        assert_eq!((lc.ok, lc.code, lc.at), (false, None, None));
    }
}
