//! Writing-pattern baselines and flags (track D, PRD §12.4, STY-3/4). STUB from B's skeleton.

use rusqlite::Connection;
use tauri::State;

use crate::state::AppState;

/// Ingest hook, step 2 of CONTRACT §6 "Ingest order". `new_analyzed_ids` are the mails that
/// became `analyzed` in this ingest. Runs inside the ingest transaction (`conn` is the
/// transaction, under a savepoint). An `Err` rolls back only this hook's changes; it is logged
/// and never blocks the ingest. A `style` trigger row must come with an `important` row
/// (INSERT OR IGNORE, `first_triggered_at` = now); B counts new `important` rows after this.
pub fn on_ingested(conn: &Connection, new_analyzed_ids: &[String]) -> Result<(), String> {
    let _ = (conn, new_analyzed_ids);
    Ok(())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn get_style(state: State<'_, AppState>, mail_id: String) -> Result<serde_json::Value, String> {
    let _ = (state, mail_id);
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn get_person_style(state: State<'_, AppState>, email: String) -> Result<serde_json::Value, String> {
    let _ = (state, email);
    Err("not implemented".into())
}
