import { formatDate } from "@/lib/utils";
import { burnHe, burnReasonText } from "./strings.he";

/** Sunday YYYY-MM-DD -> "DD/MM/YYYY – DD/MM/YYYY" (Sunday to Saturday, BRN-2). Render it in <bdi>. */
export function weekRange(sunday: string): string {
  const [y, m, d] = sunday.split("-").map(Number);
  if (!y || !m || !d) return sunday;
  const sat = new Date(Date.UTC(y, m - 1, d + 6)).toISOString().slice(0, 10);
  return burnHe.weekRange(formatDate(sunday), formatDate(sat));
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
