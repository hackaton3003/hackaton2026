// Track D commands (CONTRACT §7). Arguments are snake_case (rename_all = "snake_case").
import { invoke } from "@tauri-apps/api/core";
import type { StyMailStyle, StyPersonStyle } from "./types";

export const styApi = {
  getStyle: (mail_id: string) => invoke<StyMailStyle>("get_style", { mail_id }),
  getPersonStyle: (email: string) => invoke<StyPersonStyle>("get_person_style", { email }),
};
