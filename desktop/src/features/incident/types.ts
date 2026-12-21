// Track C (INC). Mirrors src-tauri/src/incident.
export interface IncidentPerson {
  email: string;
  name: string | null;
}

/** One member mail of an incident (INC-2). */
export interface IncidentMail {
  gmail_id: string;
  person_email: string;
  person_name: string | null;
  /** The `Date:` header: sender-controlled, kept for display only. */
  sent_at: string;
  /** When the mail reached the central inbox (what the grouping and the order use); "" if unknown. */
  received_at: string;
  threat: number;
  summary_he: string | null;
  handled: boolean;
}

export interface Incident {
  id: number;
  area_id: string;
  area_name: string;
  started_at: string;
  ended_at: string;
  max_threat: number;
  person_count: number;
  people: IncidentPerson[];
  /** Oldest first. */
  mails: IncidentMail[];
  /** Every member mail is handled (IMP-6). */
  all_handled: boolean;
}
