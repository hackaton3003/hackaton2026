// Plain-Hebrew wording of a style signal: "משפטים קצרים מהרגיל: 4 מילים במקום 17".
// Pure functions; the words live in strings.he.ts. No personality labels (STY-4).
import type { StyleSignal } from "./types";
import { styHe } from "./strings.he";

const PER100 = new Set(["newline_rate", "punct_rate", "exclaim_rate", "question_rate", "emoji_rate"]);
const PERCENT = new Set(["ratio_he", "ratio_ar", "ratio_en", "upper_ratio"]);
export const BOOL_FEATURES = new Set(["has_greeting", "has_signoff"]);
const WHOLE = new Set(["char_len", "word_count", "avg_sentence_len"]);

function round(x: number, digits = 1): string {
  const f = 10 ** digits;
  const r = Math.round(x * f) / f;
  return Number.isInteger(r) ? String(r) : r.toFixed(digits);
}

export function hourText(h: number): string {
  const norm = ((h % 24) + 24) % 24;
  let hh = Math.floor(norm);
  let mm = Math.round((norm - hh) * 60);
  if (mm === 60) {
    hh = (hh + 1) % 24;
    mm = 0;
  }
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

/** A value as the operator reads it (unit included). */
export function valueText(feature: string, v: number): string {
  if (PER100.has(feature)) return round(v * 100);
  if (PERCENT.has(feature)) return `${Math.round(v * 100)}%`;
  if (BOOL_FEATURES.has(feature)) return styHe.ofMails(`${Math.round(v * 100)}%`);
  if (feature === "send_hour") return hourText(v);
  if (WHOLE.has(feature)) return Math.round(v).toLocaleString("he-IL");
  return round(v);
}

/** One line per signal. `mean` is the person's usual value. */
export function describeSignal(s: StyleSignal): string {
  const f = s.feature;
  const g = styHe.sig;
  const mean = s.mean ?? 0;
  const up = s.z !== undefined ? s.z > 0 : s.value > mean;
  const more = up ? g.more : g.less;
  const v = valueText(f, s.value);
  const m = valueText(f, mean);
  if (BOOL_FEATURES.has(f)) {
    const what = f === "has_greeting" ? g.greeting : g.signoff;
    return s.value >= 0.5 ? g.boolOn(what) : g.boolOff(what);
  }
  switch (f) {
    case "avg_sentence_len":
      return g.sentence(up, v, m);
    case "char_len":
      return g.length(up, v, m);
    case "word_count":
      return g.words(more, v, m);
    case "upper_ratio":
      return g.upper(more, v, m);
    case "send_hour":
      return g.hour(v, m);
  }
  if (f in g.langs) return g.lang(more, g.langs[f], v, m);
  if (f in g.rates) return g.rate(more, g.rates[f], v, m);
  return g.other(styHe.features[f] ?? styHe.otherFeature, v, m);
}

/** Style signals (no distress entry), strongest first; any without a z go last. */
export function topSignals(signals: StyleSignal[], n = 3): StyleSignal[] {
  const az = (s: StyleSignal) => (s.z === undefined ? -1 : Math.abs(s.z));
  return signals
    .filter((s) => s.feature !== "distress")
    .sort((a, b) => az(b) - az(a))
    .slice(0, n);
}

/** Spread as the operator reads it: one decimal for whole-number features, so ±0.3 isn't ±0. */
export function spreadText(feature: string, std: number): string {
  if (WHOLE.has(feature)) return round(std);
  return valueText(feature, std);
}

/** signals_json from a `style` trigger; tolerant of bad input. */
export function parseSignals(json: string | null | undefined): StyleSignal[] {
  if (!json) return [];
  try {
    const v: unknown = JSON.parse(json);
    if (!Array.isArray(v)) return [];
    return v.filter(
      (s): s is StyleSignal =>
        typeof s === "object" && s !== null && typeof (s as StyleSignal).feature === "string" && typeof (s as StyleSignal).value === "number",
    );
  } catch {
    return [];
  }
}
