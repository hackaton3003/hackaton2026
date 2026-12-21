// Shared IPC types (CONTRACT §7). Owned by track B. Mirrors the serde structs in src-tauri/src.
// Each feature keeps its own types in features/<x>/types.ts; this file only re-exports them.

/** `injection` (INJ, PRD §12.7): keyword holds the family id, reason_he the app's fixed text. */
export type TriggerType = "threat" | "urgency" | "keyword" | "distress" | "style" | "injection";
export type AnalysisState = "analyzed" | "pending_analysis" | "failed";

export interface Trigger {
  type: TriggerType;
  score: number | null;
  keyword: string | null;
  reason_he: string | null;
  signals_json: string | null;
}

export interface MailRow {
  gmail_id: string;
  person_email: string;
  person_name: string | null;
  subject: string;
  original_sent_at: string;
  week_start: string;
  analysis_state: AnalysisState;
  summary_he: string | null;
  important: boolean;
  first_triggered_at: string | null;
  handled_at: string | null;
  triggers: Trigger[];
  burned: boolean;
  attachment_count: number;
}

export interface MailFilter {
  person_email?: string | null;
  important_only?: boolean | null;
  query?: string | null;
}

export interface MailPage {
  items: MailRow[];
  total: number;
  page: number;
  page_size: number;
}

export interface AnalysisOut {
  summary_he: string;
  urgency: number;
  urgency_reason_he: string;
  threat: number;
  threat_reason_he: string;
  distress: number;
  distress_reason_he: string;
  model: string;
  analyzed_at: string;
}

export interface AttachmentMeta {
  idx: number;
  original_name: string;
  mime_declared: string | null;
  mime_sniffed: string | null;
  type_group: "Image" | "Video" | "PDF" | "File";
  size: number;
  text_status: "read" | "not_read_too_large" | "not_read_type" | "error";
}

export interface MailDetail {
  row: MailRow;
  via_account: string | null;
  attribution_method: "attached" | "inline" | "autoforward" | "direct";
  date_source: "header" | "gmail_internal";
  body_text: string;
  analysis: AnalysisOut | null;
  keyword_hits: string[];
  attachments: AttachmentMeta[];
}

export interface PersonRow {
  email: string;
  name: string | null;
  display_name_hint: string | null;
  current_area_id: string | null;
  notes_he: string | null;
  first_seen_at: string;
  mail_count: number;
  last_mail_at: string | null;
}

export interface RunRow {
  run_id: string;
  ingested_at: string;
  source: string;
  result: "ok" | "error";
  error_code: string | null;
  error_message: string | null;
  pending_count: number;
  first_run: boolean;
}

export interface PushResult {
  ok: boolean;
  error: string | null;
  at: string;
}

export interface RunStatus {
  last_run: RunRow | null;
  last_error: RunRow | null;
  last_ok_at: string | null;
  pending_count: number;
  unhandled_important: number;
  runs_total: number;
  last_push: PushResult | null;
  data_dir: string;
  scheduler: SchedulerStatus;
}

/** SCHED-5 (CONTRACT §3.1), from $DATA/state/scheduler.json. Times are ISO with offset. */
export interface SchedulerStatus {
  running: boolean;
  last_started_at: string | null;
  next_run_at: string | null;
  request_pending: boolean;
  /** SCHED-7: the host's reachability check before a run. */
  last_check: LastCheck | null;
  last_attempt_at: string | null;
  /** running was set but is older than the VM limit plus a margin (host crashed). */
  stale_running: boolean;
  /** A request waited ~3 minutes with no host action (service stopped?); "run now" is allowed. */
  request_stale: boolean;
}

export interface LastCheck {
  ok: boolean;
  /** NET_DNS, GMAIL_UNREACHABLE, OLLAMA_DOWN or MODEL_MISSING when ok is false. */
  code: string | null;
  at: string | null;
}

export type Settings = Record<string, string>;

// Events (CONTRACT §7)
export interface IngestedEvent { new: number; new_important: number }
export interface RunErrorEvent { code: string; message: string }
export interface PushResultEvent { ok: boolean; error: string | null }

export * from "./features/sty/types";
export * from "./features/area/types";
export * from "./features/incident/types";
export * from "./features/burn/types";
