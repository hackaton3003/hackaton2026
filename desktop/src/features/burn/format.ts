import { formatDate } from "@/lib/utils";
import { burnHe, burnReasonText } from "./strings.he";

/** Sunday YYYY-MM-DD -> "DD/MM/YYYY – DD/MM/YYYY" (Sunday to Saturday, BRN-2). Render it in <bdi>. */
export function weekRange(sunday: string): string {
  const [y, m, d] = sunday.split("-").map(Number);
  if (!y || !m || !d) return sunday;
  const sat = new Date(Date.UTC(y, m - 1, d + 6)).toISOString().slice(0, 10);
  return burnHe.weekRange(formatDate(sunday), formatDate(sat));
}

/**
 * BRN-13: the suggested disc label W<NN>_<YYYY>: ISO 8601 week number and ISO year of the Monday in the
 * Sunday-to-Saturday week that starts on `sunday` (YYYY-MM-DD). Never derived from the person's name.
 */
export function suggestLabel(sunday: string): string {
  const [y, m, d] = sunday.split("-").map(Number);
  if (!y || !m || !d) return "";
  const thursdayOf = (t: Date) => {
    const x = new Date(t);
    x.setUTCDate(x.getUTCDate() - ((x.getUTCDay() + 6) % 7) + 3);
    return x;
  };
  const thursday = thursdayOf(new Date(Date.UTC(y, m - 1, d + 1))); // the Monday's week
  const isoYear = thursday.getUTCFullYear();
  const firstThursday = thursdayOf(new Date(Date.UTC(isoYear, 0, 4))); // week 1 holds January 4th
  const week = 1 + Math.round((thursday.getTime() - firstThursday.getTime()) / (7 * 86_400_000));
  return `W${String(week).padStart(2, "0")}_${isoYear}`;
}

/** The first character the label rule (BRN-3) refuses, or null. */
export function badLabelChar(label: string): string | null {
  return [...label].find((c) => !/[A-Za-z0-9_]/.test(c)) ?? null;
}

/** An error for display: Hebrew for a known reason code, else the raw text isolated (FSI…PDI). */
export function errorText(err: string | null | undefined): string {
  if (!err) return "";
  // Bidi controls are removed first, so an embedded PDI can't close the isolate early.
  return burnReasonText(err) ?? `\u2068${err.replace(/[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "")}\u2069`;
}
