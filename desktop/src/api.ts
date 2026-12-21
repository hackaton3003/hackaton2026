// Typed wrappers around the Tauri commands (CONTRACT §7). Arguments are snake_case
// (commands use rename_all = "snake_case").
import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  Area,
  IngestedEvent,
  MailDetail,
  MailFilter,
  MailPage,
  MailRow,
  PersonRow,
  PushResult,
  PushResultEvent,
  RunErrorEvent,
  RunStatus,
  SchedulerStatus,
  Settings,
} from "./types";

export const api = {
  listMails: (page: number, filter: MailFilter) => invoke<MailPage>("list_mails", { page, filter }),
  getMail: (id: string) => invoke<MailDetail | null>("get_mail", { id }),
  listImportant: () => invoke<MailRow[]>("list_important"),
  markHandled: (mail_id: string) => invoke<number>("mark_handled", { mail_id }),
  listPeople: () => invoke<PersonRow[]>("list_people"),
  setPersonName: (email: string, name: string | null) => invoke<void>("set_person_name", { email, name }),
  setPersonProfile: (email: string, current_area_id: string | null, notes_he: string | null) =>
    invoke<void>("set_person_profile", { email, current_area_id, notes_he }),
  getKeywords: () => invoke<string[]>("get_keywords"),
  setKeywords: (list: string[]) => invoke<string[]>("set_keywords", { list }),
  getSettings: () => invoke<Settings>("get_settings"),
  setSettings: (map: Settings) => invoke<string[]>("set_settings", { map }),
  runStatus: () => invoke<RunStatus>("run_status"),
  /** SCHED-3/4: rejects with "busy" while a run is active or a request waits. */
  requestRun: () => invoke<void>("request_run"),
  pushTest: () => invoke<PushResult>("push_test"),
  // D's command, used by B's profile form.
  listAreas: () => invoke<Area[]>("list_areas"),
};

export const events = {
  onIngested: (cb: (e: IngestedEvent) => void): Promise<UnlistenFn> =>
    listen<IngestedEvent>("mail://ingested", (ev) => cb(ev.payload)),
  onRunError: (cb: (e: RunErrorEvent) => void): Promise<UnlistenFn> =>
    listen<RunErrorEvent>("run://error", (ev) => cb(ev.payload)),
  onPushResult: (cb: (e: PushResultEvent) => void): Promise<UnlistenFn> =>
    listen<PushResultEvent>("push://result", (ev) => cb(ev.payload)),
  /** B-internal: scheduler.json or run-request.json changed (mtime). */
  onSchedulerChanged: (cb: (e: SchedulerStatus) => void): Promise<UnlistenFn> =>
    listen<SchedulerStatus>("scheduler://changed", (ev) => cb(ev.payload)),
};

export function errText(e: unknown): string {
  if (typeof e === "string") return e;
  if (e instanceof Error) return e.message;
  return String(e);
}
