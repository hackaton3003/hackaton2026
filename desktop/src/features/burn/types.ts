// Track C (burn). Mirrors src-tauri/src/burn.
/** One week of one person's mail (spec docs/specs/track-C.md §5.2). */
export interface WeekSummary {
  /** The Sunday, YYYY-MM-DD (BRN-2). */
  week_start: string;
  mail_count: number;
  unburned_count: number;
  already_burned: number;
  /** Upper bound of the unburned mails' payload: attachments plus the estimated .txt. */
  unburned_bytes: number;
  /** Discs the unburned mails need (BRN-6); 0 when everything is burned. */
  discs_needed: number;
  /** Set when the unburned mails can't be planned, e.g. "mail_too_large:<gmail_id>: ...". */
  plan_error: string | null;
}
export interface DiscRow {
  id: number;
  label: string;
  week_start: string;
  status: "ok" | "bad";
  burned_at: string;
  error: string | null;
}
export interface BurnProgressEvent { phase: "staging" | "iso" | "burn" | "verify"; percent: number }
export interface BurnDoneEvent { ok: boolean; disc_id: number | null; error: string | null }
