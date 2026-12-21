// Track C (burn). Mirrors src-tauri/src/burn.
export interface WeekSummary {
  week_start: string;
  mail_count: number;
  bytes: number;
  already_burned: number;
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
