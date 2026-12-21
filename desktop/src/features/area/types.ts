// Track D (AREA). Mirrors src-tauri/src/area. Same shape as one entry of config/areas.json.
export interface Area {
  /** `a<n>`; "" for a new area (the app assigns the id). */
  id: string;
  name: string;
  /** The name is always the first alias. */
  aliases: string[];
}
