//! Hebrew strings produced by Rust (notifications, push). UI strings live in src/strings.he.ts.

pub const NOTIFICATION_TITLE: &str = "Talos";

pub fn notification_body(n: i64) -> String {
    if n == 1 {
        "התקבל מייל חשוב חדש".to_string()
    } else {
        format!("התקבלו {n} מיילים חשובים חדשים")
    }
}

/// PUSH-2: fixed Hebrew text plus the count only. Nothing from mail.
pub fn push_body(n: i64) -> String {
    if n == 1 {
        "Talos: מייל חשוב חדש".to_string()
    } else {
        format!("Talos: {n} מיילים חשובים חדשים")
    }
}

pub const PUSH_TEST_BODY: &str = "Talos: הודעת בדיקה";
