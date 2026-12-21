//! Shared app state, handed to every command through `tauri::State<'_, AppState>`.

use rusqlite::Connection;
use std::sync::{Arc, Mutex, MutexGuard};

use crate::warn::Warnings;

pub struct AppState {
    /// The one app.sqlite connection. Lock it briefly; never across an `.await`.
    pub db: Arc<Mutex<Connection>>,
    pub warnings: Arc<Warnings>,
    /// Result of the last phone push (PUSH-4), shown in run status.
    pub last_push: Arc<Mutex<Option<crate::push::PushResult>>>,
}

impl AppState {
    pub fn conn(&self) -> Result<MutexGuard<'_, Connection>, String> {
        self.db.lock().map_err(|_| "database lock poisoned".to_string())
    }
}

/// Maps any displayable error to the `String` error type every command returns.
pub fn e<E: std::fmt::Display>(err: E) -> String {
    err.to_string()
}
