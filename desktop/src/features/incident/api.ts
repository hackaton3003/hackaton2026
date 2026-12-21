// Track C: typed wrapper around the incident command (CONTRACT §7).
import { invoke } from "@tauri-apps/api/core";
import type { Incident } from "./types";

export const incidentApi = {
  listIncidents: () => invoke<Incident[]>("list_incidents"),
};
