//! Phone alert through ntfy.sh (PRD §12.1, PUSH-1..4). Implemented after Gate 1.

use rusqlite::Connection;
use serde::Serialize;
use std::sync::{Arc, Mutex};
use tauri::AppHandle;

#[derive(Debug, Clone, Serialize)]
pub struct PushResult {
    pub ok: bool,
    pub error: Option<String>,
    pub at: String,
}

/// Sends the content-free push on a background thread (PUSH-1). Never blocks the warnings.
pub fn spawn_push(app: AppHandle, db: Arc<Mutex<Connection>>, last: Arc<Mutex<Option<PushResult>>>, n: i64) {
    let _ = (app, db, last, n);
}

#[tauri::command(rename_all = "snake_case")]
pub async fn push_test() -> Result<PushResult, String> {
    Err("not implemented".into())
}
