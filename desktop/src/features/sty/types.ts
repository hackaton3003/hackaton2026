// Track D (STY). Mirrors src-tauri/src/sty (serde, snake_case). Names are prefixed to avoid
// clashes in ../../types.ts.
export type StyleSignal = { feature: string; value: number; mean?: number; std?: number; z?: number };

export interface StyMailStyle {
  mail_id: string;
  flagged: boolean;
  signals: StyleSignal[];
  distress: number | null;
  distress_reason_he: string | null;
  distress_triggered: boolean;
}

export interface StyFeatureStat {
  feature: string;
  mean: number;
  std: number;
}

export interface StyFlagSummary {
  mail_id: string;
  sent_at: string;
  signals: StyleSignal[];
}

export interface StyPersonStyle {
  email: string;
  baseline_n: number;
  analyzed_n: number;
  min_baseline: number;
  has_baseline: boolean;
  features: StyFeatureStat[];
  recent_flags: StyFlagSummary[];
}
