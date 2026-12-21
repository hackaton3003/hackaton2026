// Track C (INC). Mirrors src-tauri/src/incident.
export interface Incident {
  id: number;
  area_id: string;
  started_at: string;
  ended_at: string;
  max_threat: number;
  person_count: number;
}
