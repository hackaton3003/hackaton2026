//! Obsidian vault (track D, PRD §12.5, CONTRACT §8). STUB from B's skeleton.
//! The vault root is `crate::paths::vault_dir()`.

use rusqlite::Connection;
use tauri::State;

use crate::state::AppState;

/// Called by B after each ingest commits (CONTRACT §6 step 5). Errors are logged and never
/// block anything (VAULT-4).
pub fn rebuild(conn: &Connection) -> Result<(), String> {
    let _ = conn;
    Ok(())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn rebuild_vault(state: State<'_, AppState>) -> Result<(), String> {
    let _ = state;
    Err("not implemented".into())
}
