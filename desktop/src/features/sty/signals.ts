// Plain-Hebrew wording of a style signal: "משפטים קצרים מהרגיל: 4 מילים במקום 17".
// Pure functions, no personality labels (STY-4).
import type { StyleSignal } from "./types";
import { styHe } from "./strings.he";

const PER100 = new Set(["newline_rate", "punct_rate", "exclaim_rate", "question_rate", "emoji_rate"]);
const PERCENT = new Set(["ratio_he", "ratio_ar", "ratio_en", "upper_ratio"]);
const BOOL = new Set(["has_greeting", "has_signoff"]);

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
  if (feature === "send_hour") return hourText(v);
  if (feature === "char_len" || feature === "word_count" || feature === "avg_sentence_len") return String(Math.round(v));
  return round(v);
}

const LANG: Record<string, string> = { ratio_he: "עברית", ratio_ar: "ערבית", ratio_en: "אנגלית" };
const RATE: Record<string, string> = {
  newline_rate: "שבירות שורה",
  punct_rate: "סימני פיסוק",
  exclaim_rate: "סימני קריאה",
  question_rate: "סימני שאלה",
  emoji_rate: "אימוג'י",
};

/** One line per signal. `mean` is the person's usual value. */
export function describeSignal(s: StyleSignal): string {
  const f = s.feature;
  if (f === "distress") return styHe.distressTag(Math.round(s.value));
  const mean = s.mean ?? 0;
  const up = s.z !== undefined ? s.z > 0 : s.value > mean;
  const v = valueText(f, s.value);
  const m = valueText(f, mean);
  if (BOOL.has(f)) {
    const what = f === "has_greeting" ? "פתיחה בברכה" : "חתימה";
    return s.value >= 0.5 ? `יש ${what} (בדרך כלל אין)` : `אין ${what} (בדרך כלל יש)`;
  }
  switch (f) {
    case "avg_sentence_len":
      return `משפטים ${up ? "ארוכים" : "קצרים"} מהרגיל: ${v} מילים במקום ${m}`;
    case "char_len":
      return `מייל ${up ? "ארוך" : "קצר"} מהרגיל: ${v} תווים במקום ${m}`;
    case "word_count":
      return `${up ? "יותר" : "פחות"} מילים מהרגיל: ${v} במקום ${m}`;
    case "upper_ratio":
      return `${up ? "יותר" : "פחות"} אותיות גדולות מהרגיל: ${v} במקום ${m}`;
    case "send_hour":
      return `נשלח בשעה לא רגילה: ${v} במקום בערך ${m}`;
  }
  if (f in LANG) return `${up ? "יותר" : "פחות"} ${LANG[f]} מהרגיל: ${v} במקום ${m}`;
  if (f in RATE) return `${up ? "יותר" : "פחות"} ${RATE[f]} מהרגיל: ${v} ל־100 תווים במקום ${m}`;
  return `${styHe.features[f] ?? f}: ${v} במקום ${m}`;
}

/** Style signals (no distress entry), strongest first. */
export function topSignals(signals: StyleSignal[], n = 3): StyleSignal[] {
  return signals
    .filter((s) => s.feature !== "distress" && s.z !== undefined)
    .sort((a, b) => Math.abs(b.z ?? 0) - Math.abs(a.z ?? 0))
    .slice(0, n);
}
