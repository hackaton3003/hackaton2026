// Track D commands (CONTRACT §7). Arguments are snake_case (rename_all = "snake_case").
import { invoke } from "@tauri-apps/api/core";
import type { Area, AreaLevel, AreaMail } from "./types";

export const areaApi = {
  listAreas: () => invoke<Area[]>("list_areas"),
  /** Replaces the whole list; a new area has id "". Returns the saved list (ids assigned). */
  setAreas: (list: Area[]) => invoke<Area[]>("set_areas", { list }),
  areaLevels: () => invoke<AreaLevel[]>("area_levels"),
  areaMails: (area_id: string) => invoke<AreaMail[]>("area_mails", { area_id }),
};
