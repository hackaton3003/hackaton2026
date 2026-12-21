//! Burning (track C, PRD §8, CONTRACT §7). STUB from B's skeleton: C replaces the bodies and
//! the types. Command names are registered in lib.rs; their signatures are C's to change.

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, State};

use crate::state::AppState;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WeekSummary {
    pub week_start: String,
    pub mail_count: i64,
    pub bytes: i64,
    pub already_burned: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiscRow {
    pub id: i64,
    pub label: String,
    pub week_start: String,
    pub status: String,
    pub burned_at: String,
    pub error: Option<String>,
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_weeks(state: State<'_, AppState>, email: String) -> Result<Vec<WeekSummary>, String> {
    let _ = (state, email);
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn start_burn(
    app: AppHandle,
    state: State<'_, AppState>,
    email: String,
    week_start: String,
    label: String,
    confirm_reburn: bool,
) -> Result<(), String> {
    let _ = (app, state, email, week_start, label, confirm_reburn);
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn cancel_burn() -> Result<(), String> {
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_discs(state: State<'_, AppState>, email: String) -> Result<Vec<DiscRow>, String> {
    let _ = (state, email);
    Err("not implemented".into())
}
