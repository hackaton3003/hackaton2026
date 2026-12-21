//! Incident correlation (track C, PRD §12.3, INC-1..3). STUB from B's skeleton.

use rusqlite::Connection;
use serde::{Deserialize, Serialize};
use tauri::State;

use crate::state::AppState;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Incident {
    pub id: i64,
    pub area_id: String,
    pub started_at: String,
    pub ended_at: String,
    pub max_threat: i64,
    pub person_count: i64,
}

/// Ingest hook, step 3 of CONTRACT §6 "Ingest order". Runs inside the ingest transaction
/// (`conn` is the transaction, under a savepoint). An `Err` rolls back only this hook's
/// changes; it is logged and never blocks the ingest.
pub fn on_ingested(conn: &Connection) -> Result<(), String> {
    let _ = conn;
    Ok(())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_incidents(state: State<'_, AppState>) -> Result<Vec<Incident>, String> {
    let _ = state;
    Err("not implemented".into())
}
