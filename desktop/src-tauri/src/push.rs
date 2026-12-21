//! Phone alert through ntfy.sh (PRD §12.1, PUSH-1..4).
//!
//! - PUSH-1: after an ingest with new important mail, the app (never the VM) sends one push
//!   to `https://ntfy.sh/<ntfy_topic>`.
//! - PUSH-2: the body is fixed Hebrew text plus the count, nothing from mail. The headers are
//!   fixed too (title, priority, tag).
//! - PUSH-3: the only host is ntfy.sh: the URL is built here from a validated topic, HTTPS
//!   only, redirects off.
//! - PUSH-4: the push runs on its own thread with short timeouts; a failure is stored for run
//!   status and emitted as `push://result`, and never touches the warnings.
//!
//! The topic works as a password: it is never logged and never put in an error message.

use regex::Regex;
use rusqlite::Connection;
use serde::Serialize;
use std::sync::{Arc, LazyLock, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, State};

use crate::state::AppState;

pub const NTFY_BASE: &str = "https://ntfy.sh/";
static TOPIC: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[a-z0-9_-]{16,64}$").unwrap());

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct PushResult {
    pub ok: bool,
    /// A short code for the UI's Hebrew text: timeout, no_connection, http_<n>, no_topic,
    /// invalid_topic or other. Details go to the log only.
    pub error: Option<String>,
    pub at: String,
}

/// `push://result` payload (CONTRACT §7).
#[derive(Debug, Clone, Serialize)]
struct PushEvent {
    ok: bool,
    error: Option<String>,
}

/// The only URL a push is ever sent to.
pub fn push_url(topic: &str) -> Result<String, String> {
    if TOPIC.is_match(topic) {
        Ok(format!("{NTFY_BASE}{topic}"))
    } else {
        Err("invalid_topic".into())
    }
}

/// The fixed request: body, title, priority and tag. Nothing here comes from mail (PUSH-2).
pub struct PushMessage {
    pub body: String,
    pub headers: [(&'static str, &'static str); 3],
}

pub fn message(body: String) -> PushMessage {
    PushMessage { body, headers: [("Title", "Talos"), ("Priority", "high"), ("Tags", "rotating_light")] }
}

fn send(topic: &str, msg: &PushMessage) -> Result<(), String> {
    let url = push_url(topic)?;
    let client = reqwest::blocking::Client::builder()
        .https_only(true)
        // PUSH-3: connect to ntfy.sh itself, never through a proxy from the environment.
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|e| {
            log::warn!("push client: {}", e.without_url());
            "other".to_string()
        })?;
    let mut req = client.post(url).body(msg.body.clone());
    for (k, v) in msg.headers {
        req = req.header(k, v);
    }
    let resp = req.send().map_err(|e| {
        let e = e.without_url();
        if e.is_timeout() {
            "timeout".to_string()
        } else if e.is_connect() {
            "no_connection".to_string()
        } else {
            log::warn!("push send: {e}");
            "other".to_string()
        }
    })?;
    if resp.status().is_success() {
        Ok(())
    } else {
        Err(format!("http_{}", resp.status().as_u16()))
    }
}

fn topic_of(db: &Mutex<Connection>) -> Result<String, String> {
    let conn = db.lock().map_err(|_| "other".to_string())?;
    crate::db::get_setting(&conn, "ntfy_topic").map_err(|_| "other".to_string())?.ok_or_else(|| "no_topic".into())
}

/// Keeps the result of the push that STARTED last (RFC 3339 local times from one clock).
fn record_newest(slot: &mut Option<PushResult>, r: PushResult) {
    let newer = match slot.as_ref().map(|p| chrono::DateTime::parse_from_rfc3339(&p.at)) {
        Some(Ok(prev)) => chrono::DateTime::parse_from_rfc3339(&r.at).map(|t| t >= prev).unwrap_or(true),
        _ => true,
    };
    if newer {
        *slot = Some(r);
    }
}

/// Sends and emits `push://result`. With `record`, the result is kept for run status (PUSH-4).
/// Test pushes are not recorded, so a passing test never hides a real push that failed.
fn deliver(
    app: &AppHandle,
    db: &Mutex<Connection>,
    last: &Mutex<Option<PushResult>>,
    msg: PushMessage,
    record: bool,
) -> PushResult {
    // Stamped with the START time: a slow older push that finishes later must not replace the
    // result of a newer one in run status.
    let started = chrono::Local::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, false);
    let res = topic_of(db).and_then(|topic| send(&topic, &msg));
    let out = PushResult { ok: res.is_ok(), error: res.err(), at: started };
    match &out.error {
        None => log::info!("push sent"),
        Some(e) => log::warn!("push failed: {e}"),
    }
    if record {
        if let Ok(mut l) = last.lock() {
            record_newest(&mut l, out.clone());
        }
    }
    let _ = app.emit("push://result", PushEvent { ok: out.ok, error: out.error.clone() });
    out
}

/// Sends the content-free push on a background thread (PUSH-1). Never blocks the warnings.
pub fn spawn_push(app: AppHandle, db: Arc<Mutex<Connection>>, last: Arc<Mutex<Option<PushResult>>>, n: i64) {
    let spawned = std::thread::Builder::new().name("push".into()).spawn(move || {
        deliver(&app, &db, &last, message(crate::strings::push_body(n)), true);
    });
    if let Err(e) = spawned {
        log::warn!("push thread: {e}");
    }
}

/// "Test push" in Settings (PUSH-3).
#[tauri::command(rename_all = "snake_case")]
pub async fn push_test(app: AppHandle, state: State<'_, AppState>) -> Result<PushResult, String> {
    let db = Arc::clone(&state.db);
    let last = Arc::clone(&state.last_push);
    tauri::async_runtime::spawn_blocking(move || {
        deliver(&app, &db, &last, message(crate::strings::PUSH_TEST_BODY.into()), false)
    })
        .await
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_ntfy_sh_with_a_valid_topic() {
        assert_eq!(push_url("abcdefghijklmnop").unwrap(), "https://ntfy.sh/abcdefghijklmnop");
        for bad in ["short", "UPPERCASEUPPERCASE", "abcdefghijklmnop/../x", "abcdefghijklmnop?x=1", "evil.com@abcdefghijk", ""] {
            assert!(push_url(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn message_is_fixed_text_and_count_only() {
        // PUSH-2: the body is built from the count alone; the headers are constants.
        let m = message(crate::strings::push_body(3));
        assert_eq!(m.body, "Talos: 3 מיילים חשובים חדשים");
        assert_eq!(message(crate::strings::push_body(1)).body, "Talos: מייל חשוב חדש");
        assert_eq!(m.headers, [("Title", "Talos"), ("Priority", "high"), ("Tags", "rotating_light")]);
    }

    #[test]
    fn an_older_push_never_replaces_a_newer_result() {
        let r = |ok: bool, at: &str| PushResult { ok, error: None, at: at.into() };
        let mut slot = None;
        record_newest(&mut slot, r(false, "2026-12-21T15:00:05+02:00"));
        record_newest(&mut slot, r(true, "2026-12-21T15:00:01+02:00")); // started earlier, finished later
        assert_eq!(slot.as_ref().unwrap().at, "2026-12-21T15:00:05+02:00");
        record_newest(&mut slot, r(true, "2026-12-21T15:01:00+02:00"));
        assert!(slot.unwrap().ok);
    }

    #[test]
    fn invalid_topic_never_reaches_the_network() {
        // The URL is checked before any client is built, and the error does not echo the topic.
        let err = send("BAD TOPIC", &message("x".into())).unwrap_err();
        assert_eq!(err, "invalid_topic");
    }
}
