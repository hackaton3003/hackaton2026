//! Warnings (IMP-4, IMP-5): desktop notification and a sound that repeats every
//! `sound_interval_min` minutes while any important mail is unhandled. The banner is drawn by
//! the webview. The sound runs on its own Rust thread, so it keeps playing while the window is
//! minimized.

use rusqlite::Connection;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};
use tauri::AppHandle;

struct WarnState {
    active: bool,
    interval: Duration,
    next: Option<Instant>,
    plays: u64,
}

pub struct Warnings {
    st: Mutex<WarnState>,
    cv: Condvar,
}

impl Warnings {
    pub fn new(interval_min: i64) -> Arc<Self> {
        Arc::new(Self {
            st: Mutex::new(WarnState {
                active: false,
                interval: minutes(interval_min),
                next: None,
                plays: 0,
            }),
            cv: Condvar::new(),
        })
    }

    /// New important mail arrived: start (or restart) the alarm, sounding right away.
    pub fn trigger(&self) {
        let mut s = self.st.lock().unwrap();
        s.active = true;
        s.next = Some(Instant::now());
        self.cv.notify_all();
    }

    /// Sync with the unhandled count. Zero stops the sound; a non-zero count keeps an alarm
    /// running (and starts one, e.g. after a restart with unhandled mail left over).
    pub fn set_unhandled(&self, unhandled: i64) {
        let mut s = self.st.lock().unwrap();
        if unhandled <= 0 {
            s.active = false;
            s.next = None;
        } else if !s.active {
            s.active = true;
            s.next = Some(Instant::now());
        }
        self.cv.notify_all();
    }

    pub fn set_interval_min(&self, m: i64) {
        let mut s = self.st.lock().unwrap();
        s.interval = minutes(m);
        if s.active {
            s.next = Some(Instant::now() + s.interval);
        }
        self.cv.notify_all();
    }

    pub fn is_active(&self) -> bool {
        self.st.lock().unwrap().active
    }

    pub fn plays(&self) -> u64 {
        self.st.lock().unwrap().plays
    }

    /// Runs the timer loop on a background thread. `play` is injected so tests can count plays.
    pub fn spawn(self: &Arc<Self>, play: fn()) {
        let me = Arc::clone(self);
        std::thread::Builder::new()
            .name("alarm".into())
            .spawn(move || me.run(play))
            .expect("spawn alarm thread");
    }

    fn run(&self, play: fn()) {
        loop {
            let mut s = self.st.lock().unwrap();
            let due = match (s.active, s.next) {
                (true, Some(t)) => t <= Instant::now(),
                _ => false,
            };
            if due {
                s.next = Some(Instant::now() + s.interval);
                s.plays += 1;
                drop(s);
                // A failing audio backend must never kill the alarm loop.
                if std::panic::catch_unwind(play).is_err() {
                    log::error!("alarm: sound playback panicked");
                }
                continue;
            }
            let wait = match (s.active, s.next) {
                (true, Some(t)) => t.saturating_duration_since(Instant::now()).min(Duration::from_secs(1)),
                _ => Duration::from_secs(1),
            };
            let _ = self.cv.wait_timeout(s, wait).unwrap();
        }
    }
}

fn minutes(m: i64) -> Duration {
    Duration::from_secs((m.clamp(1, 120) as u64) * 60)
}

pub fn count_unhandled(conn: &Connection) -> rusqlite::Result<i64> {
    conn.query_row("SELECT count(*) FROM important WHERE handled_at IS NULL", [], |r| r.get(0))
}

/// Plays a short alert pattern on the default audio device. Errors are logged, never fatal.
pub fn play_alert() {
    use rodio::source::{SineWave, Source};
    let stream = match rodio::OutputStreamBuilder::open_default_stream() {
        Ok(s) => s,
        Err(err) => {
            log::warn!("alarm: no audio output: {err}");
            return;
        }
    };
    let mut stream = stream;
    stream.log_on_drop(false);
    let sink = rodio::Sink::connect_new(stream.mixer());
    for _ in 0..3 {
        for f in [988.0_f32, 740.0] {
            sink.append(SineWave::new(f).take_duration(Duration::from_millis(220)).amplify(0.35));
        }
        // Silence between bursts (a 0 Hz SineWave panics in rodio).
        sink.append(SineWave::new(440.0).take_duration(Duration::from_millis(180)).amplify(0.0));
    }
    sink.sleep_until_end();
}

/// Hebrew desktop notification (IMP-4). The text carries the count only.
pub fn notify(app: &AppHandle, new_important: i64) {
    use tauri_plugin_notification::NotificationExt;
    let body = crate::strings::notification_body(new_important);
    if let Err(err) = app
        .notification()
        .builder()
        .title(crate::strings::NOTIFICATION_TITLE)
        .body(body)
        .show()
    {
        log::warn!("notification failed: {err}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static PLAYS: AtomicU64 = AtomicU64::new(0);
    fn fake_play() {
        PLAYS.fetch_add(1, Ordering::SeqCst);
    }

    #[test]
    fn repeats_until_handled() {
        let w = Warnings::new(1);
        // Shrink the interval for the test.
        w.st.lock().unwrap().interval = Duration::from_millis(150);
        w.spawn(fake_play);
        assert!(!w.is_active());
        w.trigger();
        {
            let mut s = w.st.lock().unwrap();
            s.interval = Duration::from_millis(150);
        }
        std::thread::sleep(Duration::from_millis(1300));
        let n = w.plays();
        assert!(n >= 3, "expected repeated plays, got {n}");
        w.set_unhandled(0);
        assert!(!w.is_active());
        let after = w.plays();
        std::thread::sleep(Duration::from_millis(500));
        assert_eq!(w.plays(), after, "sound must stop once everything is handled");
        w.set_unhandled(2);
        assert!(w.is_active(), "leftover unhandled mail keeps the alarm on");
    }
}
