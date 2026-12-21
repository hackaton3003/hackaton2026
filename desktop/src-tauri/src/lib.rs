//! Talos desktop app (PRD §7; project name Mail Sentinel). Command registration and startup.
//!
//! Shared file, owned by track B (CONTRACT §1). Every command in CONTRACT §7 is registered here;
//! C and D fill in their own modules (`burn`, `incident`, `sty`, `area`, `vault`) without editing
//! this file.

pub mod config;
pub mod configfiles;
pub mod db;
pub mod ingest;
pub mod mail;
pub mod paths;
pub mod people;
pub mod scheduler;
pub mod push;
pub mod state;
pub mod strings;
pub mod warn;

// Track C
pub mod burn;
pub mod incident;
// Track D
pub mod area;
pub mod sty;
pub mod vault;

use std::sync::{Arc, Mutex};
use tauri::Manager;

use state::AppState;

pub fn run() {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("info")).init();

    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .setup(|app| {
            std::fs::create_dir_all(paths::app_dir())
                .map_err(|e| format!("cannot create {}: {e}", paths::app_dir().display()))?;
            let conn = db::open(&paths::app_db_path())
                .map_err(|e| format!("cannot open {}: {e}", paths::app_db_path().display()))?;
            configfiles::write_missing(&conn);

            let interval = db::setting_i64(&conn, "sound_interval_min").unwrap_or(5);
            let warnings = warn::Warnings::new(interval);
            warnings.spawn(warn::play_alert);
            // Unhandled important mail left from before a restart keeps the alarm going (IMP-5).
            warnings.set_unhandled(warn::count_unhandled(&conn).unwrap_or(0));

            let db = Arc::new(Mutex::new(conn));
            let last_push = Arc::new(Mutex::new(None));
            ingest::start_watcher(
                app.handle().clone(),
                ingest::Ctx { db: Arc::clone(&db), warnings: Arc::clone(&warnings), last_push: Arc::clone(&last_push) },
            );
            scheduler::start_watcher(app.handle().clone());
            app.manage(AppState { db, warnings, last_push });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            // B
            mail::list_mails,
            mail::get_mail,
            mail::list_important,
            mail::mark_handled,
            people::list_people,
            people::set_person_name,
            people::set_person_profile,
            config::get_keywords,
            config::set_keywords,
            config::get_settings,
            config::set_settings,
            config::run_status,
            scheduler::request_run,
            push::push_test,
            // C
            burn::list_weeks,
            burn::start_burn,
            burn::cancel_burn,
            burn::list_discs,
            incident::list_incidents,
            // D
            sty::get_style,
            sty::get_person_style,
            vault::rebuild_vault,
            area::list_areas,
            area::set_areas,
            area::area_levels,
            area::area_mails,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Talos");
}
