//! Pure STY-3 math: baselines, z-scores, flag decision. No I/O.

use std::collections::BTreeMap;

pub type Features = BTreeMap<String, f64>;

pub const FEATURE_KEYS: [&str; 15] = [
    "char_len", "word_count", "avg_sentence_len", "newline_rate",
    "ratio_he", "ratio_ar", "ratio_en",
    "punct_rate", "exclaim_rate", "question_rate", "emoji_rate", "upper_ratio",
    "has_greeting", "has_signoff", "send_hour",
];

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Thresholds {
    pub min_baseline: usize,
    pub window: usize,
    pub sigma: f64,
    pub min_features: usize,
}

impl Default for Thresholds {
    fn default() -> Self {
        Self { min_baseline: 5, window: 30, sigma: 2.0, min_features: 2 }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Stat {
    pub feature: &'static str,
    pub mean: f64,
    pub std: f64,
    pub n: usize,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Signal {
    pub feature: &'static str,
    pub value: f64,
    pub mean: f64,
    pub std: f64,
    pub z: f64,
}

/// Std floor per feature: max(absolute, relative * |mean|). A perfectly regular sender
/// (std 0) otherwise turns any small change into a huge z. Tuned on docs/DEMO-MAILS.md
/// seeds: 0 leave-one-out false flags, distressed and impersonation cases still flag.
pub fn std_floor(feature: &str, mean: f64) -> f64 {
    let (abs, rel): (f64, f64) = match feature {
        "char_len" => (20.0, 0.25),
        "word_count" => (3.0, 0.25),
        "avg_sentence_len" => (2.0, 0.25),
        "newline_rate" => (0.01, 0.5),
        "ratio_he" | "ratio_ar" | "ratio_en" => (0.1, 0.0),
        "punct_rate" | "exclaim_rate" | "question_rate" | "emoji_rate" => (0.02, 0.5),
        "upper_ratio" => (0.05, 0.0),
        "has_greeting" | "has_signoff" => (0.25, 0.0),
        "send_hour" => (1.5, 0.0),
        _ => (1e-6, 0.0),
    };
    abs.max(rel * mean.abs())
}

/// Signed shortest distance from `b` to `a` on a 24 h clock, in (-12, 12].
pub fn hour_diff(a: f64, b: f64) -> f64 {
    let mut d = (a - b).rem_euclid(24.0);
    if d > 12.0 {
        d -= 24.0;
    }
    d
}

fn circular_mean_hour(hours: &[f64]) -> f64 {
    let (mut s, mut c) = (0.0, 0.0);
    for h in hours {
        let a = h / 24.0 * std::f64::consts::TAU;
        s += a.sin();
        c += a.cos();
    }
    if s.abs() < 1e-12 && c.abs() < 1e-12 {
        return hours.first().copied().unwrap_or(0.0); // undefined (evenly spread): pick one
    }
    (s.atan2(c) / std::f64::consts::TAU * 24.0).rem_euclid(24.0)
}

/// Baseline over `history` (already limited to the window, unflagged, analyzed).
/// Sample std (n-1). send_hour uses the circular mean and circular distances.
pub fn baseline(history: &[Features]) -> Vec<Stat> {
    let mut out = Vec::new();
    for key in FEATURE_KEYS {
        let vals: Vec<f64> = history.iter().filter_map(|f| f.get(key).copied()).filter(|v| v.is_finite()).collect();
        let n = vals.len();
        if n == 0 {
            continue;
        }
        let (mean, devs): (f64, Vec<f64>) = if key == "send_hour" {
            let m = circular_mean_hour(&vals);
            (m, vals.iter().map(|v| hour_diff(*v, m)).collect())
        } else {
            let m = vals.iter().sum::<f64>() / n as f64;
            (m, vals.iter().map(|v| v - m).collect())
        };
        let std = if n > 1 { (devs.iter().map(|d| d * d).sum::<f64>() / (n - 1) as f64).sqrt() } else { 0.0 };
        out.push(Stat { feature: key, mean, std, n });
    }
    out
}

/// z-score of every feature of `f` against `stats`, using the floored std.
pub fn zscores(stats: &[Stat], f: &Features) -> Vec<Signal> {
    stats
        .iter()
        .filter_map(|s| {
            let value = *f.get(s.feature)?;
            if !value.is_finite() {
                return None;
            }
            let eff = s.std.max(std_floor(s.feature, s.mean));
            let diff = if s.feature == "send_hour" { hour_diff(value, s.mean) } else { value - s.mean };
            Some(Signal { feature: s.feature, value, mean: s.mean, std: eff, z: diff / eff })
        })
        .collect()
}

/// STY-3 decision for one mail. `history` = the person's earlier analyzed, unflagged
/// mails, newest first. Returns the signals beyond sigma (sorted by |z| desc) when
/// flagged, else None. `prior_analyzed` = count of all earlier analyzed mails (flagged
/// included), which gates the flag per CONTRACT §6.
pub fn evaluate(history_newest_first: &[Features], prior_analyzed: usize, f: &Features, t: &Thresholds) -> Option<Vec<Signal>> {
    // CONTRACT §6: gate on all earlier analyzed mails; the std needs at least 2 unflagged ones.
    if prior_analyzed < t.min_baseline || history_newest_first.len() < 2 {
        return None;
    }
    let window = &history_newest_first[..history_newest_first.len().min(t.window.max(1))];
    let stats = baseline(window);
    let mut hits: Vec<Signal> = zscores(&stats, f).into_iter().filter(|s| s.z.abs() >= t.sigma).collect();
    if hits.len() < t.min_features.max(1) {
        return None;
    }
    hits.sort_by(|a, b| b.z.abs().total_cmp(&a.z.abs()).then(a.feature.cmp(b.feature)));
    Some(hits)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn feats(pairs: &[(&str, f64)]) -> Features {
        let mut f: Features = FEATURE_KEYS.iter().map(|k| (k.to_string(), 0.0)).collect();
        f.insert("send_hour".into(), 10.0);
        for (k, v) in pairs {
            f.insert(k.to_string(), *v);
        }
        f
    }

    fn regular(n: usize) -> Vec<Features> {
        (0..n)
            .map(|i| feats(&[("char_len", 200.0 + i as f64), ("avg_sentence_len", 15.0), ("has_greeting", 1.0), ("has_signoff", 1.0), ("ratio_he", 1.0)]))
            .collect()
    }

    #[test]
    fn no_flag_before_min_baseline() {
        let t = Thresholds::default();
        let odd = feats(&[("char_len", 20.0), ("ratio_en", 1.0)]);
        assert!(evaluate(&regular(4), 4, &odd, &t).is_none());
        assert!(evaluate(&regular(5), 5, &odd, &t).is_some());
    }

    #[test]
    fn earlier_flagged_mails_count_toward_min_baseline() {
        // 5 earlier analyzed mails, 1 of them flagged (so only 4 in the history): still eligible
        let t = Thresholds::default();
        let odd = feats(&[("char_len", 20.0), ("ratio_en", 1.0)]);
        assert!(evaluate(&regular(4), 5, &odd, &t).is_some());
        assert!(evaluate(&regular(1), 5, &odd, &t).is_none(), "std needs 2 mails");
    }

    #[test]
    fn min_baseline_is_a_setting() {
        let t = Thresholds { min_baseline: 8, ..Default::default() };
        let odd = feats(&[("char_len", 20.0), ("ratio_en", 1.0)]);
        assert!(evaluate(&regular(7), 7, &odd, &t).is_none());
        assert!(evaluate(&regular(8), 8, &odd, &t).is_some());
    }

    #[test]
    fn flag_needs_min_features() {
        let t = Thresholds::default();
        let hist = regular(10);
        let one = feats(&[("char_len", 204.0), ("avg_sentence_len", 15.0), ("has_greeting", 0.0), ("has_signoff", 1.0), ("ratio_he", 1.0)]);
        assert!(evaluate(&hist, 10, &one, &t).is_none(), "one feature off must not flag");
        let two = feats(&[("char_len", 204.0), ("avg_sentence_len", 15.0), ("has_greeting", 0.0), ("has_signoff", 0.0), ("ratio_he", 1.0)]);
        let sig = evaluate(&hist, 10, &two, &t).expect("two features off flags");
        assert_eq!(sig.len(), 2);
        let t3 = Thresholds { min_features: 3, ..Default::default() };
        assert!(evaluate(&hist, 10, &two, &t3).is_none());
    }

    #[test]
    fn sigma_is_a_setting() {
        let hist = regular(10);
        // avg_sentence_len 15 -> floor max(2, 3.75)=3.75; 7.5 is z=-2.0; char_len 200+4.5 floor 51 -> z small
        let f = feats(&[("char_len", 204.5), ("avg_sentence_len", 7.5), ("has_greeting", 0.5), ("has_signoff", 1.0), ("ratio_he", 1.0)]);
        assert!(evaluate(&hist, 10, &f, &Thresholds { sigma: 2.0, ..Default::default() }).is_some());
        assert!(evaluate(&hist, 10, &f, &Thresholds { sigma: 2.5, ..Default::default() }).is_none());
    }

    #[test]
    fn std_floor_prevents_huge_z_for_regular_sender() {
        // identical history: raw std = 0
        let hist: Vec<Features> = (0..10).map(|_| feats(&[("char_len", 100.0), ("exclaim_rate", 0.0)])).collect();
        let stats = baseline(&hist);
        let s = stats.iter().find(|s| s.feature == "char_len").unwrap();
        assert_eq!(s.std, 0.0);
        let z = zscores(&stats, &feats(&[("char_len", 110.0), ("exclaim_rate", 0.01)]));
        for sig in &z {
            assert!(sig.z.is_finite());
            assert!(sig.z.abs() < 1.0, "{} z={}", sig.feature, sig.z);
        }
    }

    #[test]
    fn send_hour_is_circular() {
        assert!((hour_diff(0.5, 23.5) - 1.0).abs() < 1e-9);
        assert!((hour_diff(23.5, 0.5) + 1.0).abs() < 1e-9);
        assert!((hour_diff(12.0, 0.0) - 12.0).abs() < 1e-9);
        // history around midnight: mean must be ~0, not ~12
        let hist: Vec<Features> = [23.0, 23.5, 0.0, 0.5, 1.0, 23.75].iter().map(|h| feats(&[("send_hour", *h)])).collect();
        let stats = baseline(&hist);
        let s = stats.iter().find(|s| s.feature == "send_hour").unwrap();
        assert!(hour_diff(s.mean, 0.0).abs() < 0.5, "mean {}", s.mean);
        assert!(s.std < 1.5);
        let z = zscores(&stats, &feats(&[("send_hour", 0.25)]));
        let zh = z.iter().find(|s| s.feature == "send_hour").unwrap();
        assert!(zh.z.abs() < 1.0, "00:15 is normal for a midnight writer, z={}", zh.z);
        let z = zscores(&stats, &feats(&[("send_hour", 12.0)]));
        let zh = z.iter().find(|s| s.feature == "send_hour").unwrap();
        assert!(zh.z.abs() >= 2.0, "noon is unusual, z={}", zh.z);
    }

    #[test]
    fn window_limits_history() {
        // 3 newest are english, 20 older are hebrew; window 3 -> english-only baseline
        let mut hist: Vec<Features> = (0..3).map(|_| feats(&[("ratio_en", 1.0), ("has_signoff", 1.0)])).collect();
        hist.extend((0..20).map(|_| feats(&[("ratio_he", 1.0), ("has_greeting", 1.0)])));
        let f = feats(&[("ratio_en", 1.0), ("has_signoff", 1.0)]);
        let small = Thresholds { window: 3, min_baseline: 3, ..Default::default() };
        assert!(evaluate(&hist, 23, &f, &small).is_none());
        let wide = Thresholds { window: 30, min_baseline: 3, ..Default::default() };
        assert!(evaluate(&hist, 23, &f, &wide).is_some());
    }

    #[test]
    fn signals_sorted_by_abs_z() {
        let hist = regular(6);
        let f = feats(&[("char_len", 20.0), ("ratio_en", 1.0), ("ratio_he", 0.0)]);
        let s = evaluate(&hist, 6, &f, &Thresholds::default()).unwrap();
        for w in s.windows(2) {
            assert!(w[0].z.abs() >= w[1].z.abs());
        }
    }

    #[test]
    fn missing_or_nan_features_are_skipped() {
        let mut f = feats(&[]);
        f.remove("char_len");
        f.insert("word_count".into(), f64::NAN);
        let z = zscores(&baseline(&regular(6)), &f);
        assert!(z.iter().all(|s| s.feature != "char_len" && s.feature != "word_count"));
    }
}
