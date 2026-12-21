// Track D (AREA). Mirrors src-tauri/src/area. Same shape as one entry of config/areas.json.
export interface Area {
  /** `a<n>`; "" for a new area (the app assigns the id). */
  id: string;
  name: string;
  /** The name is always the first alias. */
  aliases: string[];
}

/** AREA-3: an area's level over the last `window_h` hours (area_levels). */
export interface AreaLevel {
  id: string;
  name: string;
  /** Max threat 0-10 among the area's mails in the window. */
  level: number;
  mail_count: number;
  people_count: number;
  window_h: number;
}

/** AREA-4: one mail of an area (area_mails), newest first. */
export interface AreaMail {
  gmail_id: string;
  person_email: string;
  person_name: string | null;
  subject: string;
  summary_he: string | null;
  original_sent_at: string;
  threat: number | null;
  /** "mail": an alias was named; "profile": the sender's current area (AREA-2b). */
  source: "mail" | "profile";
  in_window: boolean;
}
