//! `$DATA` layout (CONTRACT §2). Every module gets its paths from here.
//!
//! `MAIL_SENTINEL_DATA` overrides the root, so tests and the Gate 1 screenshot run can use a
//! temp dir. It changes nothing else about the app (there is no dev mode, PRD §1).

use std::path::PathBuf;

pub const DEFAULT_DATA: &str = "/var/lib/mail-sentinel";

pub fn data_dir() -> PathBuf {
    std::env::var_os("MAIL_SENTINEL_DATA")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(DEFAULT_DATA))
}
pub fn config_dir() -> PathBuf {
    data_dir().join("config")
}
pub fn runs_dir() -> PathBuf {
    data_dir().join("runs")
}
pub fn app_dir() -> PathBuf {
    data_dir().join("app")
}
pub fn app_db_path() -> PathBuf {
    app_dir().join("app.sqlite")
}
pub fn vault_dir() -> PathBuf {
    data_dir().join("vault")
}
