//! Areas (track D, PRD §12.2, AREA-1..4). STUB from B's skeleton.
//! B's profile form calls `list_areas()` and reads `id` and `name` from each entry.

use serde::{Deserialize, Serialize};
use tauri::State;

use crate::state::AppState;

/// Same shape as one entry of config/areas.json (CONTRACT §3).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Area {
    pub id: String,
    pub name: String,
    pub aliases: Vec<String>,
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_areas(state: State<'_, AppState>) -> Result<Vec<Area>, String> {
    let _ = state;
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_areas(state: State<'_, AppState>, list: Vec<Area>) -> Result<(), String> {
    let _ = (state, list);
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn area_levels(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let _ = state;
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn area_mails(state: State<'_, AppState>, area_id: String) -> Result<serde_json::Value, String> {
    let _ = (state, area_id);
    Err("not implemented".into())
}
